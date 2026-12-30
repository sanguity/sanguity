#!/usr/bin/env python3
"""Notifications (#1130, server/notify.py), against a fake ntfy server: off until an admin sets a notification server
and someone turns them on; https only unless the server is on the local network, an http name connected to at the
address checked; the access token write-only (never in an answer), sent as Authorization: Bearer, the environment's
winning (a bad one ignored, never quoted), each sent only to the scheme and host it's for; each person's own topic
(unguessable, made new on request), a profile's notifications only to the topics of the people who turned them on
and can still see it, one each; each person's choice per profile they can see and per kind; new records (a pull's own call is test_connections.py's, in
its incremental pull) and doses due, each sent once (a restart makes none again), a paused line or one with Remind me
off none, in the line's time zone; retried, and logged in Install activity without its words when it never goes
through; listed under Outside connections; and no notification carries anything of the records (every payload's words
checked). Fictional people only; nothing real is contacted.

  python3 tests/test_notify.py
"""
import ast, glob, io, json, logging, os, re, socket, sys, tempfile, time, unittest
from datetime import date, datetime, timedelta
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-notify-test-")
ORIGIN = "https://health.example.test"
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"), PUBLIC_ORIGINS=ORIGIN)
os.environ.pop("NOTIFY_TOKEN", None)
os.makedirs(os.path.join(TMP, "records"))
os.makedirs(os.path.join(TMP, "keys"))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import (accounts, activity, atrest, crypto, db as dbm, jobs, main, manage, med_log, med_reminders, med_supply, medications, notify,   # noqa: E402
                    profiles as prof, records, settings, supply, twofactor, uploads, watch_store)
from tests import netguard   # noqa: E402
from tests.fakentfy import FakeNtfy   # noqa: E402

H = {"X-Sanguity": "1"}
PW = {"ada": "a fictional admin's long passphrase", "kim": "seventeen quiet orange kites", "lee": "maple tunnel brisk saddle"}
TOKEN = "tk_fictional0token0never0shown"
TODAY = date.today()
D = lambda n: (TODAY + timedelta(days=n)).isoformat()
# what the records hold: none of it may reach a notification
MED, LAB = "Fictionamide 10 mg tablet", "Fictional glucose"
RECORDS = {"built": "2026-11-01T00:00:00+00:00", "source": "fictional",
           "events": [{"id": 1, "t": D(-200), "k": "med", "title": MED, "sub": ""},
                      {"id": 2, "t": D(-3), "k": "visit", "title": "Annual physical (fictional)", "sub": "Dr Example"}],
           "details": {"1": {"type": "med", "instructions": "One tablet by mouth, with breakfast"}},
           "labs": [{"id": 3, "name": LAB, "unit": "mg/dL", "pts": [[D(-3), 187]]}], "costs": []}
RECORD_WORDS = ("fictionamide", "10 mg", "tablet", "breakfast", "glucose", "187", "mg/dl", "physical", "dr example",
                "08:00", "dose of", "metformin")
LABS_CSV = ("Date,Test,Result,Units,Reference Range,Flag,Panel\n"   # (whats-new 4) a lab file to upload; fictional
            "03/04/2025,Hemoglobin,121,g/L,135-175,L,CBC\n"
            "03/04/2025,Platelet Count,455,x10E9/L,150-400,H,CBC\n")
WIRE = {"Host", "Accept-Encoding", "Content-Length", "Title", "Content-Type", "Click"}   # http.client's own and request()'s
logging.getLogger("sanguity.security").setLevel(logging.ERROR)
logging.getLogger("sanguity.notify").setLevel(logging.ERROR)


def client():
    return TestClient(main.app, base_url="http://testserver")


def setUpModule():
    netguard.install()


def tearDownModule():
    netguard.uninstall()
    netguard.check()


_READY = False


def _ready():
    global _READY
    dbm.init()
    db = dbm.connect()
    if not _READY:
        atrest.check_key(db); atrest.load_pepper(db); prof.bootstrap(db)
        from server import settings_import   # (#1158) what the environment sets (PUBLIC_ORIGINS, above), taken in once
        settings_import.take(db, say=lambda *a: None)
        _READY = True
    return db


def words_of(post):
    """A post's body and headers, lower case, but the token and the fake server's port: any free one, which may hold a
    word's digits (40187)."""
    heads = {k.lower(): v for k, v in post["headers"].items() if k.lower() != "authorization"}
    heads["host"] = re.sub(r":\d+\Z", "", heads["host"])
    return (post["body"] + " " + " ".join(f"{k}: {v}" for k, v in heads.items())).lower()


class Notify(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db = _ready()
        cls.uid = {n: accounts.create(db, n, is_admin=n == "ada", password=pw)[0] for n, pw in PW.items()}
        db.execute("UPDATE users SET totp_secret=? WHERE id=?", (crypto.enc(twofactor.new_secret()), cls.uid["ada"]))
        cls.pid = prof.create_profile(db, "Ben", owner_id=cls.uid["kim"])
        cls.other = prof.create_profile(db, "Mira (fictional)", owner_id=cls.uid["lee"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (cls.uid["lee"], cls.pid))
        with dbm.transaction(db):
            records.store(db, cls.pid, RECORDS, "dataset")
        cls.med = next(iter(med_reminders.current(db, cls.pid)))
        db.close()
        cls.ntfy = FakeNtfy()
        cls.all_posts = []

    @classmethod
    def tearDownClass(cls):
        cls.ntfy.stop()

    def setUp(self):
        self.ntfy.posts, self.ntfy.status = [], 200
        main.sec.throttle._fails.clear()
        db = dbm.connect()
        for t in ("notify_optins", "notify_sent", "notify_topics", "med_reminders", "outside_contacts"):
            db.execute(f"DELETE FROM {t}")
        db.execute("DELETE FROM meta WHERE k IN (?, ?, ?)", (notify.TOKEN_META, notify.ENV_META, notify.TOPICS_META))
        notify._tested.clear()
        notify._refills_seen.clear()
        settings.clear(db, ["notify.url"], "install")
        db.close()

    def tearDown(self):
        self.all_posts.extend(self.ntfy.posts)

    # ------------------------------------------------------------ helpers
    def db(self):
        db = dbm.connect()
        self.addCleanup(db.close)
        return db

    def signed_in(self, name):
        c = client()
        r = c.post("/api/login", json={"username": name, "password": PW.get(name) or RPW[name]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        if r.json().get("two_factor"):
            db = dbm.connect()
            secret = crypto.dec(db.execute("SELECT totp_secret FROM users WHERE username=?", (name,)).fetchone()[0])
            db.execute("UPDATE users SET totp_last_step=0 WHERE username=?", (name,))
            db.close()
            code = twofactor._code(secret, int(time.time() // twofactor.PERIOD))
            r = c.post("/api/login/code", json={"ticket": r.json()["ticket"], "code": code}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
        return c

    def set_server(self, url=None):
        settings.put(self.db(), "notify.url", url or self.ntfy.url)

    def opt_in(self, name, kind, pid=None, ago=0):
        db = self.db()
        notify.choose(db, self.uid[name], pid or self.pid, kind, True)
        if ago:
            db.execute("UPDATE notify_optins SET created=created-? WHERE user_id=?", (ago, self.uid[name]))

    def line(self, times=("08:00",), tz="UTC", on=True, paused=False, asneeded=False):
        db = self.db()
        r = med_reminders.check(db, self.pid, self.med, list(times), list(med_reminders.DAYS), D(-30), None, tz,
                                amounts=[{"amount": 1, "unit": "tablet"} for _ in times], asneeded=asneeded)
        rid = med_reminders.add(db, self.pid, {"id": self.uid["kim"], "username": "kim"}, r, active=on)
        if paused:
            med_reminders.change(db, self.pid, rid, {"id": self.uid["kim"], "username": "kim"}, paused=True)
        return rid

    @staticmethod
    def at(hm, tz="UTC", day=None):
        from zoneinfo import ZoneInfo
        h, m = map(int, hm.split(":"))
        return datetime.combine(day or TODAY, datetime.min.time().replace(hour=h, minute=m), ZoneInfo(tz)).timestamp()

    def bodies(self):
        return [p["body"] for p in self.ntfy.posts]

    def topic(self, name):
        return "/" + notify.topic(self.db(), self.uid[name])

    def keep_imports(self):
        """(whats-new 4) the imports a test adds to Ben go after it (records.drop), so the next starts from RECORDS alone."""
        before = set(records.imports(self.db(), self.pid))
        def drop():
            db = dbm.connect()
            try:
                with dbm.transaction(db):
                    records.drop(db, self.pid, [i for i in records.imports(db, self.pid) if i not in before])
            finally:
                db.close()
        self.addCleanup(drop)

    # ------------------------------------------------------------ off by default
    def test_nothing_is_sent_or_contacted_before_a_server_is_set(self):
        self.assertFalse(notify.configured())
        kim = self.signed_in("kim")
        r = kim.put("/api/me/notify", json={"profile": self.pid, "kind": "results", "on": True}, headers=H)
        self.assertEqual(r.status_code, 409, "no opting in to a server that isn't there")
        self.assertFalse(kim.get("/api/me/notify").json()["set_up"])
        db = self.db()
        self.opt_in("kim", "doses", ago=86400)
        self.line(times=("08:00",))
        self.assertEqual(notify.due_doses(db, now=self.at("08:01")), 0)
        notify.new_results(db, self.pid, 1)
        self.assertEqual(notify.run_queued(db), 0)
        self.assertEqual(self.ntfy.posts, [])
        self.assertNotIn("notifications", kim.get("/api/outside").json())

    def test_https_only_unless_the_server_is_on_the_local_network(self):
        ok = ["https://ntfy.example.test", "http://192.168.1.20", "http://10.0.0.5:8080", "http://ntfy.lan/under",
              "http://ntfy", "http://[fd00::1]", "http://100.101.1.2", "https://ntfy.example.test/ntfy", ""]
        for u in ok:
            self.assertEqual(settings.notify_url(u), u)
        self.assertEqual(settings.notify_url("https://ntfy.example.test/"), "https://ntfy.example.test")
        for u in ["http://ntfy.example.test", "http://8.8.8.8", "ftp://ntfy.lan", "https://user:pw@ntfy.example.test",
                  "https://ntfy.example.test/?x=1", "https://ntfy.example.test/#t"]:
            with self.assertRaises(settings.SettingError, msg=u):
                settings.notify_url(u)
        # a name sent to over http: refused as it's sent unless every address it has is local
        port = self.ntfy.host.split(":")[1]
        self.set_server(f"http://ntfy.lan:{port}")
        db = self.db()
        notify.topic(db, self.uid["kim"])
        with mock.patch("server.net.resolve", return_value=["8.8.4.4"]):
            with self.assertRaisesRegex(notify.SendError, "isn't on the local network"):
                notify.send(db, "test", self.uid["kim"])
        # ...and connected to at the address checked, never looked up again (#1130's review: DNS rebinding): the name
        # resolves once, to this machine; a second lookup would go elsewhere
        answers, real = iter([["127.0.0.1"], ["8.8.4.4"]]), socket.getaddrinfo

        def numeric_only(host, *a, **k):   # (connecting to an address looks it up as itself: no name is looked up)
            if host != "127.0.0.1":
                raise AssertionError(f"looked up {host} again")
            return real(host, *a, **k)
        with mock.patch("server.net.resolve", side_effect=lambda *a: next(answers)), \
                mock.patch("socket.getaddrinfo", side_effect=numeric_only):
            notify.send(db, "test", self.uid["kim"])
        (p,) = self.ntfy.posts
        self.assertEqual((p["headers"]["Host"], p["path"]), (f"ntfy.lan:{port}", self.topic("kim")))

    # ------------------------------------------------------------ the admin's settings
    def test_the_server_its_write_only_token_and_test(self):
        ada = self.signed_in("ada")
        r = ada.put("/api/settings/install/notify.url", json={"value": "http://ntfy.example.test"}, headers=H)
        self.assertEqual(r.status_code, 400)
        self.assertIn("https://", r.json()["detail"])
        r = ada.put("/api/settings/install/notify.url", json={"value": self.ntfy.url}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        r = ada.put("/api/settings/install/notify/token", json={"token": TOKEN}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        for path in ("/api/settings/install/notify", "/api/settings/install", "/api/outside", "/api/activity"):
            got = ada.get(path)
            self.assertNotIn(TOKEN, got.text, path)
        d = ada.get("/api/settings/install/notify").json()
        self.assertEqual((d["token"], d["host"]), ("install", self.ntfy.host))
        r = ada.post("/api/settings/install/notify/test", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        (p,) = self.ntfy.posts
        self.assertEqual(p["path"], self.topic("ada"), "the admin's own topic")
        self.assertRegex(p["path"], r"^/sanguity-[A-Za-z0-9_-]{24}$")
        self.assertEqual(p["headers"]["Authorization"], "Bearer " + TOKEN)
        self.assertEqual(p["headers"]["Title"], "Sanguity")
        self.assertEqual(p["headers"]["Click"], ORIGIN, "tapping opens Sanguity")
        self.assertEqual(p["body"], notify.message("test"))
        # the token is kept for that scheme and host alone: a server elsewhere, or the same host over the other scheme,
        # has none until one is saved for it
        for elsewhere in ("https://ntfy.example.test", "https://" + self.ntfy.host):
            self.set_server(elsewhere)
            self.assertIsNone(notify.token_source(self.db()))
            self.assertNotIn("Authorization", notify.request(self.db(), "test", claim=True)[1])
        self.set_server()
        self.assertEqual(notify.token_source(self.db()), "install")
        # removed; and the environment's wins, and can't be changed here
        self.assertIsNone(ada.put("/api/settings/install/notify/token", json={"token": ""}, headers=H).json()["token"])
        with mock.patch.dict(os.environ, {"NOTIFY_TOKEN": "tk_from_the_environment"}):
            self.assertEqual(ada.get("/api/settings/install/notify").json()["token"], "environment")
            self.assertEqual(ada.put("/api/settings/install/notify/token", json={"token": "x"}, headers=H).status_code, 409)
            self.assertEqual(notify.request(self.db(), "test", claim=True)[1]["Authorization"], "Bearer tk_from_the_environment")
        # a failed test says why, and the admin's actions are in Install activity by name only
        self.ntfy.status = 403
        notify._tested.clear()
        r = ada.post("/api/settings/install/notify/test", headers=H)
        self.assertEqual(r.status_code, 502)
        self.assertIn("refused the access token", r.json()["detail"])
        acts = [e["action"] for e in activity.for_accounts(self.db())]
        for a in ("notify.test", "notify.token", "settings.install"):
            self.assertIn(a, acts)
        # someone who isn't an admin can't
        kim = self.signed_in("kim")
        self.assertEqual(kim.get("/api/settings/install/notify").status_code, 403)
        self.assertEqual(kim.post("/api/settings/install/notify/test", headers=H).status_code, 403)

    def test_the_token_change_needs_the_fresh_check(self):
        ada = self.signed_in("ada")
        self.set_server()
        self.db().execute("UPDATE sessions SET verified_at=0 WHERE user_id=?", (self.uid["ada"],))
        r = ada.put("/api/settings/install/notify/token", json={"token": TOKEN}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "reauth_required"))
        self.assertIsNone(notify.token_source(self.db()))

    # ------------------------------------------------------------ each person's choices
    def test_each_person_opts_in_per_profile_they_can_see_and_per_kind(self):
        self.set_server()
        kim, lee = self.signed_in("kim"), self.signed_in("lee")
        d = kim.get("/api/me/notify").json()
        self.assertTrue(d["set_up"])
        self.assertEqual(d["profiles"], [{"id": self.pid, "name": "Ben", "results": False, "doses": False,
                                          "refills": False, "refills_named": False}])   # owner OK 2026-12-19
        r = kim.put("/api/me/notify", json={"profile": self.pid, "kind": "results", "on": True}, headers=H)
        self.assertEqual(r.json()["profiles"][0], {"id": self.pid, "name": "Ben", "results": True, "doses": False,
                                                   "refills": False, "refills_named": False})   # owner OK 2026-12-19
        self.assertEqual(kim.put("/api/me/notify", json={"profile": self.other, "kind": "results", "on": True}, headers=H).status_code,
                         404, "not a profile kim can see")
        self.assertEqual(kim.put("/api/me/notify", json={"profile": self.pid, "kind": "labs", "on": True}, headers=H).status_code, 400)
        # a viewer may too, on their own; lee's choice isn't kim's
        r = lee.put("/api/me/notify", json={"profile": self.pid, "kind": "doses", "on": True}, headers=H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual({p["id"]: p for p in r.json()["profiles"]}[self.pid],
                         {"id": self.pid, "name": "Ben", "results": False, "doses": True,
                          "refills": False, "refills_named": False})   # owner OK 2026-12-19
        self.assertFalse(kim.get("/api/me/notify").json()["profiles"][0]["doses"])
        # in the profile's activity, for its owners
        log = [e for e in activity.for_profile(self.db(), self.pid, action="notify")]
        self.assertLessEqual({("kim", "results", True), ("lee", "doses", True)}, {(e["actor"], e["detail"]["kind"], e["detail"]["on"]) for e in log})
        # someone whose access ends gets none
        db = self.db()
        notify.choose(db, self.uid["lee"], self.pid, "results", True)
        db.execute("DELETE FROM memberships WHERE user_id=? AND profile_id=?", (self.uid["lee"], self.pid))
        try:
            db.execute("DELETE FROM notify_optins WHERE user_id=?", (self.uid["kim"],))
            self.assertEqual(notify.wanting(db, self.pid, "results"), [])
        finally:
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (self.uid["lee"], self.pid))

    def test_an_opt_in_ends_with_the_access_it_was_made_with(self):   # #1571
        """kim removes lee from Ben: lee's opt-ins for Ben end for good (lee could no longer see or turn them off), so
        sharing Ben with lee again doesn't send Ben's notifications to lee's topic before lee chooses them again. Lee's
        opt-ins for another profile, and kim's for Ben, stay."""
        self.set_server()
        kim, lee = self.signed_in("kim"), self.signed_in("lee")
        for c, pid, kind in ((lee, self.pid, "results"), (lee, self.pid, "doses"), (lee, self.other, "results"), (kim, self.pid, "results")):
            self.assertEqual(c.put("/api/me/notify", json={"profile": pid, "kind": kind, "on": True}, headers=H).status_code, 200)
        self.addCleanup(lambda: dbm.connect().execute("INSERT OR IGNORE INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')",
                                                       (self.uid["lee"], self.pid)))
        r = kim.delete(f"/api/profiles/{self.pid}/members/{self.uid['lee']}", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        r = kim.put(f"/api/profiles/{self.pid}/members", json={"username": "lee", "role": "viewer"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        db = self.db()
        self.assertEqual(notify.wanting(db, self.pid, "results"), [self.uid["kim"]])
        self.assertEqual(notify.wanting(db, self.pid, "doses"), [])
        self.assertEqual(notify.wanting(db, self.other, "results"), [self.uid["lee"]])
        self.assertEqual({p["id"]: (p["results"], p["doses"]) for p in lee.get("/api/me/notify").json()["profiles"]}[self.pid],
                         (False, False), "back on Ben, lee chooses again")
        # an admin disables lee's account, then enables it: lee's opt-ins ended with the access, as the calendar feeds do
        for c, pid in ((lee, self.pid), (kim, self.pid)):
            self.assertEqual(c.put("/api/me/notify", json={"profile": pid, "kind": "results", "on": True}, headers=H).status_code, 200)
        ada = self.signed_in("ada")
        self.addCleanup(self._run, "UPDATE users SET disabled=0 WHERE id=?", self.uid["lee"])
        for off in (True, False):
            r = ada.patch(f"/api/users/{self.uid['lee']}", json={"disabled": off, "force": True}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(notify.wanting(db, self.pid, "results"), [self.uid["kim"]])
        self.assertEqual(notify.wanting(db, self.other, "results"), [], "every profile's: the account was disabled")
        self.assertFalse(db.execute("SELECT 1 FROM notify_optins WHERE user_id=?", (self.uid["lee"],)).fetchone())

    def _run(self, q, *args):
        db = dbm.connect()
        try:
            db.execute(q, args)
        finally:
            db.close()

    # ------------------------------------------------------------ each person's own topic (#1130's review)
    def test_each_person_has_their_own_topic_and_gets_one_each(self):
        self.set_server()
        kim, lee = self.signed_in("kim"), self.signed_in("lee")
        for c in (kim, lee):
            c.put("/api/me/notify", json={"profile": self.pid, "kind": "results", "on": True}, headers=H)
        tk, tl = kim.get("/api/me/notify").json()["topic"], lee.get("/api/me/notify").json()["topic"]
        self.assertNotEqual(tk, tl)
        self.assertTrue(tk.startswith(self.ntfy.url + "/sanguity-"))
        db = self.db()
        with dbm.transaction(db):
            notify.new_results(db, self.pid, 80)
        self.assertEqual(notify.run_queued(db), 2)
        self.assertEqual(sorted(p["path"] for p in self.ntfy.posts), sorted([self.topic("kim"), self.topic("lee")]))
        self.assertEqual(self.bodies(), ["Sanguity: new records for Ben"] * 2)   # (#1670) decision 9  # owner OK 2026-12-19
        # kept encrypted
        raw = db.execute("SELECT topic FROM notify_topics WHERE user_id=?", (self.uid["kim"],)).fetchone()[0]
        self.assertNotIn("sanguity-", raw)

    def test_someone_without_access_never_gets_one(self):
        """lee's access to Ben ends: nothing more of Ben's reaches lee's topic, made or queued; kim's still does. And
        mira's profile, which kim can't see, never reaches kim's."""
        self.set_server()
        db = self.db()
        self.opt_in("kim", "results")
        self.opt_in("lee", "results")
        self.opt_in("lee", "results", pid=self.other)
        with dbm.transaction(db):
            notify.new_results(db, self.pid, 81)   # queued for both
        db.execute("UPDATE notify_sent SET created=created-?", (notify.RESULTS_QUIET,))   # (#1670) 82 isn't held back by 81: what this test checks is access, not coalescing  # owner OK 2026-12-19
        db.execute("DELETE FROM memberships WHERE user_id=? AND profile_id=?", (self.uid["lee"], self.pid))
        self.addCleanup(lambda: dbm.connect().execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')",
                                                       (self.uid["lee"], self.pid)))
        with dbm.transaction(db):
            notify.new_results(db, self.pid, 82)
            notify.new_results(db, self.other, 83)
        notify.run_queued(db)
        got = sorted((p["path"], p["body"]) for p in self.ntfy.posts)
        self.assertEqual(got, sorted([(self.topic("kim"), "Sanguity: new records for Ben")] * 2   # (#1670) decision 9  # owner OK 2026-12-19
                                     + [(self.topic("lee"), "Sanguity: new records for Mira (fictional)")]))   # (#1670) decision 9  # owner OK 2026-12-19
        self.assertEqual(db.execute("SELECT state FROM notify_sent WHERE key=?", (f"results:81:{self.uid['lee']}",)).fetchone()[0], "dropped")
        # a disabled account gets none either
        db.execute("UPDATE users SET disabled=1 WHERE id=?", (self.uid["kim"],))
        try:
            with dbm.transaction(db):
                notify.new_results(db, self.pid, 84)
            self.assertEqual(notify.wanting(db, self.pid, "results"), [])
        finally:
            db.execute("UPDATE users SET disabled=0 WHERE id=?", (self.uid["kim"],))

    def test_make_a_new_topic_and_a_test_to_ones_own(self):
        self.set_server()
        kim = self.signed_in("kim")
        old = kim.get("/api/me/notify").json()["topic"]
        self.assertEqual(kim.get("/api/me/notify").json()["topic"], old, "kept")
        new = kim.post("/api/me/notify/topic", headers=H).json()["topic"]
        self.assertNotEqual(new, old)
        self.assertEqual(kim.post("/api/me/notify/test", headers=H).status_code, 200)
        self.assertEqual([p["path"] for p in self.ntfy.posts], [self.topic("kim")])
        self.assertEqual(self.ntfy.posts[0]["path"], "/" + new.rsplit("/", 1)[1], "the new one, never the old")
        self.assertEqual(kim.post("/api/me/notify/test", headers=H).status_code, 502, "not again at once")
        acts = [e["action"] for e in activity.for_accounts(self.db())]
        self.assertIn("notify.topic", acts)
        self.assertFalse(any(old.rsplit("/", 1)[1] in json.dumps(e) or new.rsplit("/", 1)[1] in json.dumps(e)
                             for e in activity.for_accounts(self.db())), "no topic in any log")

    def test_another_server_makes_every_topic_new_asked_first(self):
        """(#1130's re-review) An admin pointing the server at a host of their own learns no topic used afterwards."""
        ada, kim = self.signed_in("ada"), self.signed_in("kim")
        self.assertEqual(ada.put("/api/settings/install/notify.url", json={"value": self.ntfy.url}, headers=H).status_code, 200)
        old = {n: kim.get("/api/me/notify").json()["topic"].rsplit("/", 1)[1] if n == "kim" else notify.topic(self.db(), self.uid[n])
               for n in ("kim", "lee")}
        # the same origin (a path under it): kept, nothing asked
        self.assertEqual(ada.put("/api/settings/install/notify.url", json={"value": self.ntfy.url + "/ntfy"}, headers=H).status_code, 200)
        self.assertEqual(notify.topic(self.db(), self.uid["kim"]), old["kim"])
        for other in ("https://" + self.ntfy.host, "https://ntfy.example.test"):   # another scheme, or host
            r = ada.put("/api/settings/install/notify.url", json={"value": other}, headers=H)
            self.assertEqual(r.status_code, 409, r.text)
            c = r.json()["detail"]["confirm"]
            self.assertEqual(c["count"], 2)
            self.assertIn("every person's topic new", c["message"])
            r = ada.put("/api/settings/install/notify.url", json={"value": other, "confirm": "2"}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            new = {n: notify.topic(self.db(), self.uid[n]) for n in ("kim", "lee")}
            self.assertTrue(all(new[n] != old[n] for n in new), (old, new))
            self.assertEqual(kim.get("/api/me/notify").json()["topic"], other + "/" + new["kim"], "the new address shown")
            old = new
        self.assertIn("another server", settings.get_def("notify.url").help)

    def test_a_reset_makes_the_persons_topic_new(self):
        """(#1130's re-review) An admin's password or second-factor reset, one's own password change or two-factor
        sign-in turned off, a recovery code's sign-in: that person's topic made new (no one else's; none made for
        someone who has none)."""
        self.set_server()
        db = self.db()
        for n in ("kim", "lee"):
            notify.topic(db, self.uid[n])

        def renewed(do):
            before = {n: notify.topic(db, self.uid[n], make=False) for n in ("kim", "lee")}
            do()
            after = {n: notify.topic(db, self.uid[n], make=False) for n in ("kim", "lee")}
            return after["kim"] != before["kim"] and after["lee"] == before["lee"]
        self.assertTrue(renewed(lambda: accounts.set_temp_password(db, self.uid["kim"])), "an admin's password reset")
        db.execute("UPDATE users SET pw_hash=?, must_change_pw=0, temp_pw_expires=NULL WHERE id=?",
                   (main.sec.hash_password(PW["kim"]), self.uid["kim"]))
        self.assertTrue(renewed(lambda: accounts.turn_off_2fa(db, self.uid["kim"], passkeys_too=True)), "an admin's 2FA reset")
        self.assertTrue(renewed(lambda: accounts.turn_off_2fa(db, self.uid["kim"])), "one's own 2FA turned off")
        kim = self.signed_in("kim")
        self.assertTrue(renewed(lambda: self.assertEqual(kim.post("/api/me/password", json={"current": PW["kim"], "new": "another fictional long passphrase"},
                                                                   headers=H).status_code, 200)), "one's own password changed")
        db.execute("UPDATE users SET pw_hash=? WHERE id=?", (main.sec.hash_password(PW["kim"]), self.uid["kim"]))
        accounts.set_temp_password(db, self.uid["ada"])   # someone with no topic gets none made
        self.assertIsNone(notify.topic(db, self.uid["ada"], make=False))
        db.execute("UPDATE users SET pw_hash=?, must_change_pw=0, temp_pw_expires=NULL WHERE id=?",
                   (main.sec.hash_password(PW["ada"]), self.uid["ada"]))

    def test_signing_out_other_devices_or_removing_a_passkey_makes_the_topic_new(self):
        """(#1194) Sign out all other devices and removing a passkey are what a lost phone is for, as a password
        change: that person's topic is made new (no one else's), and the reply says so, for the page to ask them to
        subscribe again; someone with no topic gets none made, and the reply says nothing of one."""
        self.set_server()
        db = self.db()
        for n in ("kim", "lee"):
            notify.topic(db, self.uid[n])
        kim, phone = self.signed_in("kim"), self.signed_in("kim")

        def renewed(do):
            before = {n: notify.topic(db, self.uid[n], make=False) for n in ("kim", "lee")}
            r = do()
            self.assertEqual(r.status_code, 200, r.text)
            after = {n: notify.topic(db, self.uid[n], make=False) for n in ("kim", "lee")}
            self.assertEqual(after["lee"], before["lee"], "someone else's topic")
            return after["kim"] != before["kim"] and r.json().get("notify_topic") is True
        self.assertTrue(renewed(lambda: kim.post("/api/sessions/revoke-others", headers=H)), "Sign out all other devices")
        self.assertEqual(phone.get("/api/me", headers=H).status_code, 401)
        db.execute("INSERT INTO passkeys(user_id, credential_id, public_key, rp_id, name, created) VALUES(?, ?, ?, ?, ?, ?)",
                   (self.uid["kim"], "fictional-credential", b"\x00", "testserver", "Lost phone", int(time.time())))
        pk = db.execute("SELECT id FROM passkeys WHERE credential_id='fictional-credential'").fetchone()[0]
        self.assertTrue(renewed(lambda: kim.request("DELETE", f"/api/me/passkeys/{pk}", json={"password": PW["kim"]}, headers=H)),
                        "a passkey removed")
        self.assertTrue(renewed(lambda: kim.post("/api/me/password", json={"current": PW["kim"], "new": "another fictional long passphrase"},
                                                 headers=H)), "a password changed")
        db.execute("UPDATE users SET pw_hash=? WHERE id=?", (main.sec.hash_password(PW["kim"]), self.uid["kim"]))
        # the page says it, for each of the three (and two-factor sign-in turned off, #1558): subscribe again
        with open(os.path.join(ROOT, "www", "js", "account.js"), encoding="utf-8") as f:
            page = f.read()
        self.assertEqual(page.count("topicGone(r.notify_topic)"), 4)
        # with the server since unset, the topic is still made new, but the reply doesn't say so: the page's
        # Notifications section isn't shown, so it couldn't be subscribed to there
        settings.clear(db, ["notify.url"], "install")
        before = notify.topic(db, self.uid["kim"], make=False)
        r = kim.post("/api/sessions/revoke-others", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("notify_topic", r.json())
        self.assertNotEqual(notify.topic(db, self.uid["kim"], make=False), before)
        db.execute("DELETE FROM notify_topics WHERE user_id=?", (self.uid["kim"],))
        r = kim.post("/api/sessions/revoke-others", headers=H)
        self.assertNotIn("notify_topic", r.json())
        self.assertIsNone(notify.topic(db, self.uid["kim"], make=False))

    def test_every_renewal_is_said_or_marked_until_copied_or_tested(self):
        """(#1558) Each way the topic is made new along with another change (not Make a new topic) marks their
        Notifications card (GET /api/me/notify's renewed: "Your notification topic is new: subscribe to it again"): an
        admin's password or two-factor reset (whose reply says nothing of it: it isn't the admin's topic), their own two-factor sign-in
        turned off and a recovery code's sign-in (whose replies say it too, for the page to), a password change, Sign
        out all other devices, and another notification server. The mark is the person's alone, and goes once the
        address is copied (DELETE /api/me/notify/renewed), a test is sent to it, or they make a new topic themselves."""
        self.set_server()
        db = self.db()
        for n in ("kim", "lee"):
            notify.topic(db, self.uid[n])
        marked = lambda n: db.execute("SELECT renewed FROM notify_topics WHERE user_id=?", (self.uid[n],)).fetchone()[0] is not None
        unmark = lambda: db.execute("UPDATE notify_topics SET renewed=NULL")
        kim_back = lambda: db.execute("UPDATE users SET pw_hash=?, must_change_pw=0, temp_pw_expires=NULL, totp_secret=NULL WHERE id=?",
                                      (main.sec.hash_password(PW["kim"]), self.uid["kim"]))
        self.addCleanup(kim_back)
        kim = self.signed_in("kim")
        self.assertIs(kim.get("/api/me/notify").json()["renewed"], False, "none before")
        # an admin's resets: marked, and the admin's reply says nothing of a topic
        ada = self.signed_in("ada")
        for change in ({"reset_password": True}, {"disable_2fa": True}):
            r = ada.patch(f"/api/users/{self.uid['kim']}", json=change, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertNotIn("notify_topic", r.json())
            self.assertEqual((marked("kim"), marked("lee")), (True, False), change)
            unmark(); kim_back()
        # one's own two-factor sign-in turned off: said and marked
        db.execute("UPDATE users SET totp_secret=? WHERE id=?", (crypto.enc(twofactor.new_secret()), self.uid["kim"]))
        kim = self.signed_in("kim")
        r = kim.post("/api/me/2fa/off", json={"password": PW["kim"]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIs(r.json().get("notify_topic"), True)
        self.assertTrue(marked("kim"))
        unmark()
        # a recovery code's sign-in: said and marked, and the page that signs in says it
        db.execute("UPDATE users SET totp_secret=? WHERE id=?", (crypto.enc(twofactor.new_secret()), self.uid["kim"]))
        code = accounts.new_recovery_codes(db, self.uid["kim"])[0]
        kim = client()
        r = kim.post("/api/login", json={"username": "kim", "password": PW["kim"]}, headers=H)
        r = kim.post("/api/login/code", json={"ticket": r.json()["ticket"], "code": code}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIs(r.json().get("notify_topic"), True)
        self.assertTrue(marked("kim"))
        self.assertIs(kim.get("/api/me/notify").json()["renewed"], True, "the card's mark")
        with open(os.path.join(ROOT, "www", "js", "login.js"), encoding="utf-8") as f:
            login = f.read()
        self.assertIn("j.notify_topic", login)
        self.assertIn("subscribe to it again", login)
        # copied: the mark goes, and only the person's own
        notify.renew(db, self.uid["lee"])
        r = kim.delete("/api/me/notify/renewed", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIs(r.json()["renewed"], False)
        self.assertEqual((marked("kim"), marked("lee")), (False, True))
        self.assertEqual(client().delete("/api/me/notify/renewed", headers=H).status_code, 401)
        kim_back(); unmark()
        # a password change and Sign out all other devices: said (test_signing_out_other_devices_…) and marked
        kim = self.signed_in("kim")
        self.assertEqual(kim.post("/api/me/password", json={"current": PW["kim"], "new": "another fictional long passphrase"},
                                  headers=H).status_code, 200)
        self.assertTrue(marked("kim"))
        kim_back()
        # a test sent to it: the mark goes; not when the test doesn't go through
        kim = self.signed_in("kim")
        self.ntfy.status = 500
        self.assertEqual(kim.post("/api/me/notify/test", headers=H).status_code, 502)
        self.assertTrue(marked("kim"), "a test that didn't arrive")
        notify._tested.clear()
        self.ntfy.status = 200
        self.assertEqual(kim.post("/api/me/notify/test", headers=H).status_code, 200)
        self.assertFalse(marked("kim"))
        self.assertEqual(kim.post("/api/sessions/revoke-others", headers=H).status_code, 200)
        self.assertTrue(marked("kim"))
        # making a new topic oneself: nothing to mark, as the card says it there and then
        self.assertIs(kim.post("/api/me/notify/topic", headers=H).json()["renewed"], False)
        self.assertFalse(marked("kim"))
        # another notification server makes every topic new: each marked
        unmark()
        self.set_server("https://ntfy.elsewhere.example.test")
        self.assertIs(kim.get("/api/me/notify").json()["renewed"], True)
        self.assertEqual((marked("kim"), marked("lee")), (True, True))

    def test_the_renewed_mark_comes_with_an_upgrade(self):
        """(#1558) The schema step that adds notify_topics.renewed: a topic made before it is unmarked."""
        import shutil, sqlite3
        step = next(i for i, sql in enumerate(dbm.SCHEMA) if "notify_topics ADD COLUMN renewed" in sql)
        path = os.path.join(tempfile.mkdtemp(prefix="sanguity-notify-upgrade-"), "upgrade.db")
        self.addCleanup(shutil.rmtree, os.path.dirname(path), True)
        con = sqlite3.connect(path, isolation_level=None)
        self.addCleanup(con.close)
        with mock.patch.object(dbm, "SCHEMA", dbm.SCHEMA[:step]):   # weakened: builds a database from before this step to test its upgrade; SCHEMA itself is not under test
            dbm.upgrade(con)
        con.execute("INSERT INTO users(username, pw_hash, created) VALUES('fictional', 'x', 0)")
        con.execute("INSERT INTO notify_topics(user_id, topic, created) VALUES(1, 'sealed', 0)")
        dbm.upgrade(con)
        self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        self.assertIn("renewed", [r[1] for r in con.execute("PRAGMA table_info(notify_topics)")])
        self.assertEqual(con.execute("SELECT renewed FROM notify_topics").fetchall(), [(None,)])

    def test_a_restore_keeps_todays_topics_choices_and_token(self):
        from server import backup
        self.assertLessEqual({"notify_topics", "notify_optins", "notify_sent"}, set(backup.ACCESS_TABLES))
        self.assertLessEqual({notify.TOKEN_META, notify.ENV_META}, set(backup.INSTALL_META))
        self.assertIn(("notify_topics", "user_id", "topic"), atrest.FIELDS)

    def test_a_token_through_a_key_rotation(self):   # #1177, as the proxy password
        """A key rotation reseals the saved token, so it's sent once the old key is removed; one sealed with a key no
        longer there reads as none saved (said in the log, never the token), not an error."""
        from server import config
        self.set_server()
        db = self.db()
        try:
            notify.set_token(db, "tk_rotated_1177")
            before = dbm.meta_get(db, notify.TOKEN_META)
            crypto.add_key(config.KEY_FILE)
            crypto.keyring.reset()
            atrest.seal_everything(db)
            with open(config.KEY_FILE, encoding="ascii") as f:
                lines = f.read().splitlines()
            keys = [l for l in lines if l.strip() and not l.startswith("#")]
            with open(config.KEY_FILE, "w", encoding="ascii") as f:   # the old key removed
                f.write("\n".join([l for l in lines if l.startswith("#")] + keys[:1]) + "\n")
            crypto.keyring.reset()
            self.assertEqual(notify.token(db), "tk_rotated_1177")
            dbm.meta_set(db, notify.TOKEN_META, before)   # one sealed with the removed key
            with self.assertLogs("sanguity.notify", "WARNING") as logs:
                self.assertEqual(notify.token(db), "")
                self.assertIsNone(notify.token_source(db))
            self.assertFalse(any("tk_rotated" in m for m in logs.output))
        finally:
            notify.set_token(db, "")

    # ------------------------------------------------------------ the environment's token (#1130's review)
    def test_an_environment_token_that_cant_be_sent_is_ignored_unquoted(self):
        self.set_server()
        db = self.db()
        notify.topic(db, self.uid["kim"])
        bad = "tk_secret_word\nX-Injected: yes"
        notify._warned.clear()
        with mock.patch.dict(os.environ, {"NOTIFY_TOKEN": bad}), self.assertLogs("sanguity.notify", "WARNING") as logs:
            self.assertEqual(notify.token(db, claim=True), "")
            notify.send(db, "test", self.uid["kim"])
        self.assertNotIn("Authorization", self.ntfy.posts[0]["headers"])
        self.assertNotIn("X-Injected", self.ntfy.posts[0]["headers"])
        self.assertFalse(any("tk_secret_word" in m for m in logs.output))
        # a header http.client refuses all the same: a SendError that doesn't quote it
        with mock.patch.object(notify, "request", return_value=(b"x", {"Authorization": "Bearer tk_secret_word\r\nX: y"})):
            with self.assertRaises(notify.SendError) as e:
                notify.send(db, "test", self.uid["kim"])
        self.assertNotIn("tk_secret_word", str(e.exception))

    def test_the_environment_token_goes_to_the_first_scheme_and_host_alone(self):
        self.set_server()
        db = self.db()
        notify.topic(db, self.uid["kim"])
        with mock.patch.dict(os.environ, {"NOTIFY_TOKEN": "tk_env_one"}):
            notify.send(db, "test", self.uid["kim"])
            self.assertEqual(self.ntfy.posts[-1]["headers"]["Authorization"], "Bearer tk_env_one")
            for elsewhere in ("https://" + self.ntfy.host, "https://ntfy.example.test"):
                self.set_server(elsewhere)
                self.assertEqual(notify.token_source(db), "environment-elsewhere")
                self.assertNotIn("Authorization", notify.request(db, "test", claim=True)[1])
            self.set_server()
            self.assertEqual(notify.token_source(db), "environment")
        with mock.patch.dict(os.environ, {"NOTIFY_TOKEN": "tk_env_two"}):   # a new token: kept for the next server it goes to
            self.set_server("https://ntfy.example.test")
            self.assertEqual(notify.request(db, "test", claim=True)[1]["Authorization"], "Bearer tk_env_two")
            self.set_server()
            self.assertNotIn("Authorization", notify.request(db, "test", claim=True)[1])

    def test_the_loop_logs_no_exceptions_words(self):
        with mock.patch.object(notify, "tick", side_effect=ValueError("Invalid header value b'Bearer tk_secret_word'")), \
                mock.patch.object(notify._wake, "wait", side_effect=lambda t: notify._stop.set()), \
                self.assertLogs("sanguity.notify", "ERROR") as logs:
            notify._stop.clear()
            notify._loop()
        notify._stop.clear()
        self.assertEqual(logs.output, ["ERROR:sanguity.notify:notifications: ValueError"])

    # ------------------------------------------------------------ new results
    def test_new_results_once_each_and_only_when_wanted(self):
        self.set_server()
        db = self.db()
        with dbm.transaction(db):
            notify.new_results(db, self.pid, 41)   # nobody wants them yet
        self.assertEqual(notify.run_queued(db), 0)
        self.opt_in("kim", "doses")   # another kind isn't this one
        with dbm.transaction(db):
            notify.new_results(db, self.pid, 41)
        self.assertEqual(notify.run_queued(db), 0)
        self.opt_in("kim", "results")
        for _ in range(2):   # the same pull's twice (a restart) is one
            with dbm.transaction(db):
                notify.new_results(db, self.pid, 42)
        self.assertEqual(notify.run_queued(db), 1)
        self.assertEqual(notify.run_queued(db), 0)
        self.assertEqual(self.bodies(), ["Sanguity: new records for Ben"])   # (#1670) decision 9  # owner OK 2026-12-19
        db.execute("UPDATE notify_sent SET created=created-?", (notify.RESULTS_QUIET,))   # (#1670) 43 and 44 aren't held back by 42  # owner OK 2026-12-19
        # a pull rolled back makes none
        with self.assertRaises(RuntimeError), dbm.transaction(db):
            notify.new_results(db, self.pid, 43)
            raise RuntimeError("the pull failed")
        self.assertEqual(notify.run_queued(db), 0)
        # turned off before it's sent: dropped
        with dbm.transaction(db):
            notify.new_results(db, self.pid, 44)
        notify.choose(db, self.uid["kim"], self.pid, "results", False)
        self.assertEqual(notify.run_queued(db), 0)
        self.assertEqual(db.execute("SELECT state FROM notify_sent WHERE key LIKE 'results:44:%'").fetchone()[0], "dropped")

    def test_new_records_within_ten_minutes_are_one_notification(self):   # (#1670, whats-new 4; Owner question 1 (b))
        self.set_server()
        self.opt_in("lee", "results")
        db, lee = self.db(), self.uid["lee"]
        keys = lambda: [r[0] for r in db.execute("SELECT key FROM notify_sent ORDER BY id")]   # noqa: E731
        for iid in (90, 91, 92):   # an upload in three files, or a pull and a typed result
            with dbm.transaction(db):
                notify.new_results(db, self.pid, iid)
        self.assertEqual(keys(), [f"results:90:{lee}"])
        self.assertEqual(notify.run_queued(db), 1)
        with dbm.transaction(db):
            notify.new_results(db, self.pid, 93)   # sent, and still within ten minutes: held back too
        self.assertEqual(keys(), [f"results:90:{lee}"])
        db.execute("UPDATE notify_sent SET created=created-?", (notify.RESULTS_QUIET,))
        with dbm.transaction(db):
            notify.new_results(db, self.pid, 94)   # ten minutes on
        self.assertEqual(notify.run_queued(db), 1)
        self.assertEqual(self.bodies(), ["Sanguity: new records for Ben"] * 2)
        db.execute("UPDATE notify_sent SET state='failed' WHERE key=?", (f"results:94:{lee}",))
        with dbm.transaction(db):
            notify.new_results(db, self.pid, 95)   # a failed one holds nothing back
        self.opt_in("lee", "results", pid=self.other)
        with dbm.transaction(db):
            notify.new_results(db, self.other, 96)   # nor does another profile's (made, not sent: the allowed-words test reads Ben's)
        self.assertEqual(keys()[-2:], [f"results:95:{lee}", f"results:96:{lee}"])

    def test_who_brought_it_isnt_told_and_rebuilds_and_imports_of_nothing_tell_no_one(self):   # (#1670, whats-new 4)
        self.set_server()
        self.opt_in("kim", "results")
        self.opt_in("lee", "results")
        self.keep_imports()
        db, kim, lee = self.db(), self.uid["kim"], self.uid["lee"]
        visit = {"events": [{"id": 1, "t": D(-1), "k": "visit", "title": "Visit (fictional)"}], "details": {}, "labs": [], "costs": []}
        nothing = {"events": [], "details": {}, "labs": [], "costs": []}

        def told(data, origin, by=None, job=None):
            """who'd be told of one import of data into Ben: stored, its job made (who started it, who saved it), imported()"""
            db.execute("DELETE FROM notify_sent")
            with dbm.transaction(db):
                iid = records.store(db, self.pid, data, origin, by=by)
                if job is not None:
                    up = uploads.create(db, self.pid, job[0])
                    db.execute("""INSERT INTO jobs(profile_id, upload_id, created_by, confirmed_by, state, importer, import_id, created)
                                  VALUES(?, ?, ?, ?, 'done', 'csv', ?, 1)""", (self.pid, up, job[0], job[1], iid))
                notify.imported(db, self.pid, iid)
            return sorted(r[0] for r in db.execute("SELECT user_id FROM notify_sent"))
        self.assertEqual(told(visit, "manual", by=kim), [lee])                # typed in by kim
        self.assertEqual(told(visit, "upload", job=(kim, kim)), [lee])        # kim's upload, saved by kim
        self.assertEqual(told(visit, "sync", job=(None, None)), [kim, lee])   # a scheduled pull: both
        self.assertEqual(told(visit, "sync", job=(kim, None)), [lee])         # a pull kim started (Owner question 3)
        self.assertEqual(told(visit, "dataset"), [kim, lee])                  # the command line: both
        self.assertEqual(told(visit, "build"), [])                            # the setup build's rebuild: never
        self.assertEqual(told(nothing, "sync", job=(None, None)), [])         # an import of nothing
        with self.assertRaises(RuntimeError), dbm.transaction(db):            # rolled back with its import: none
            notify.imported(db, self.pid, records.store(db, self.pid, visit, "dataset"))
            raise RuntimeError("the save failed")
        self.assertEqual(db.execute("SELECT COUNT(*) FROM notify_sent").fetchone()[0], 0)

    # ------------------------------------------------------------ doses
    def test_a_dose_due_is_sent_once_at_its_time(self):
        self.set_server()
        db = self.db()
        self.opt_in("kim", "doses", ago=3 * 86400)
        self.line(times=("08:00", "08:00", "20:00"))   # two at one time: one notification
        self.assertEqual(notify.due_doses(db, now=self.at("07:59")), 0, "not before its time")
        self.assertEqual(notify.due_doses(db, now=self.at("08:01")), 1)
        self.assertEqual(notify.due_doses(db, now=self.at("08:02")), 0, "made once: again (a restart) makes none")
        self.assertEqual(notify.run_queued(db), 1)
        self.assertEqual(self.bodies(), ["Sanguity: a dose is due for Ben"])
        self.assertEqual(notify.due_doses(db, now=self.at("20:20")), 0, "noticed too late (the server was stopped): none")
        self.assertEqual(notify.due_doses(db, now=self.at("08:05", day=TODAY + timedelta(days=1))), 1, "the next day's")

    def logged(self, t, status="taken", slot=None, med=None, tz="", at=None, **kw):
        """A dose logged of the medication (kim's), at its own time unless at (a moment) says when, gone after the test."""
        db = self.db()
        with dbm.transaction(db):
            did = med_log.add(db, self.pid, {"id": self.uid["kim"], "username": "kim"},
                              {"med": med or self.med, "name": MED, "t": t, "status": status, "note": "", "slot": slot, "amount": None, "unit": "", "tz": tz, **kw})
            day = date.fromisoformat(t[:10])
            db.execute("UPDATE med_doses SET created=? WHERE id=?", (int(at or self.at(t[11:], tz or "UTC", day)), did))
        self.addCleanup(self.db().execute, "DELETE FROM med_doses WHERE id=?", (did,))
        return did

    def phone(self, *rows):
        """What the profile's phone sent of its medications, for this test."""
        path = watch_store.own_path(self.pid)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        crypto.write_file(path, json.dumps({"tz": "UTC", "med_doses": [list(r) for r in rows]}).encode())
        db = self.db()
        was = db.execute("SELECT watch_file FROM profiles WHERE id=?", (self.pid,)).fetchone()[0]
        db.execute("UPDATE profiles SET watch_file=? WHERE id=?", (path, self.pid))
        self.addCleanup(self.db().execute, "UPDATE profiles SET watch_file=? WHERE id=?", (was, self.pid))

    def test_a_dose_logged_already_isnt_said_to_be_due(self):
        """Given at 07:50 and logged, by a tap or from the phone, or said to be skipped: 08:00 tells no one; another
        medication's, another day's or the evening's logged says nothing of it, nor one of two at 08:00"""
        self.set_server()
        db = self.db()
        for who in ("kim", "lee"):
            self.opt_in(who, "doses", ago=3 * 86400)
        self.line(times=("08:00", "20:00"))
        due = lambda day=TODAY: notify.due_doses(db, now=self.at("08:01", day=day))   # noqa: E731
        self.logged(D(0) + "T07:50", slot="08:00")
        self.assertEqual(due(), 0)
        self.logged(D(1) + "T07:50")   # typed with no time of the schedule
        self.assertEqual(due(TODAY + timedelta(days=1)), 0)
        self.logged(D(2) + "T07:50", "skipped", "08:00")
        self.assertEqual(due(TODAY + timedelta(days=2)), 0)
        self.phone((D(3) + "T07:52:00Z", MED, "taken", 1, "tablet", "Apple Health"))
        self.assertEqual(due(TODAY + timedelta(days=3)), 0)
        self.logged(D(4) + "T07:50", med="another")
        self.logged(D(4) + "T07:51", slot="20:00")
        self.assertEqual(due(TODAY + timedelta(days=4)), 2)
        self.line(times=("08:00",))
        self.logged(D(5) + "T07:50", slot="08:00")
        self.assertEqual(due(TODAY + timedelta(days=5)), 2, "two at 08:00, one logged")

    def test_only_the_dose_surely_logged_is_held_back(self):
        """A dose logged holds back the reminder of its own time alone, by the moments they are, whatever clock each was
        written by; when it may be another's, the reminder goes out"""
        from zoneinfo import ZoneInfo
        self.set_server()
        db = self.db()
        self.opt_in("kim", "doses", ago=3 * 86400)
        ny, yesterday = "America/New_York", TODAY - timedelta(days=1)
        def due(hm, tz="UTC", day=TODAY):
            db.execute("DELETE FROM notify_sent")
            return notify.due_doses(db, now=self.at(hm, tz, day) + 60)
        def fresh(times, tz="UTC"):
            db.execute("DELETE FROM med_reminders")
            db.execute("DELETE FROM med_doses")
            self.line(times=times, tz=tz)
        fresh(("08:00", "14:00", "20:00"), ny)
        moment = datetime.fromtimestamp(self.at("08:00", ny), ZoneInfo("Europe/London")).strftime("%Y-%m-%dT%H:%M")
        self.logged(moment, tz="Europe/London")
        self.assertEqual((due("08:00", ny), due("14:00", ny), due("20:00", ny)), (0, 1, 1), "given at 08:00 in New York, logged in London's time")
        fresh(("20:00",), ny)
        self.logged(D(0) + "T20:00", slot="20:00", tz=ny, at=self.at("20:05", ny, yesterday))
        self.assertEqual(due("20:00", ny), 1, "pressed the evening before, already the next day in Sydney")
        fresh(("20:00",), ny)
        there = datetime.fromtimestamp(self.at("19:50", ny), ZoneInfo("Australia/Sydney")).strftime("%Y-%m-%dT%H:%M")
        self.logged(there, slot="20:00", tz="Australia/Sydney")
        self.assertEqual((due("20:00", ny), due("20:00", ny, yesterday)), (0, 1), "by its row, a little ahead")
        fresh(("08:00", "20:00"))
        self.logged(D(0) + "T06:30", "late")
        self.assertEqual((due("08:00"), due("20:00")), (1, 1), "last night's, taken late")
        self.logged(D(0) + "T09:00", "late")
        self.assertEqual((due("08:00"), due("20:00")), (0, 1))
        fresh(("08:00", "10:00", "12:00"))
        self.logged(D(0) + "T08:00", slot="08:00")
        self.phone((D(0) + "T08:03:00Z", MED, "taken", 1, "tablet", "Apple Health"))
        self.assertEqual((due("08:00"), due("10:00"), due("12:00")), (0, 1, 1), "tapped, and sent by the phone")
        fresh(("08:00", "10:00"))
        self.logged(D(0) + "T08:00", slot="08:00", at=self.at("09:40"))
        self.phone((D(0) + "T09:39:00Z", MED, "taken", 1, "tablet", "Apple Health"))
        self.assertEqual(due("10:00"), 1, "taken at 09:39, said by hand to be the 08:00")
        fresh(("08:00", "10:00"))
        self.phone((D(0) + "T09:00:00Z", MED, "taken", 1, "tablet", "Apple Health"))
        self.assertEqual((due("08:00"), due("10:00")), (1, 1), "as near to both")
        self.phone((D(0) + "T09:50:00Z", MED, "taken", 1, "tablet", "Apple Health"))
        self.assertEqual(due("10:00"), 0)
        fresh(("08:00", "08:00"))
        self.logged(D(0) + "T08:00", slot="08:00")
        self.phone((D(0) + "T08:03:00Z", MED, "taken", 1, "tablet", "Apple Health"))
        self.assertEqual(due("08:00"), 1, "two at 08:00, one logged twice")

    def test_a_dose_with_no_time_given_holds_back_one_just_ahead_alone(self):
        """Logged for no time of the schedule, or sent by the phone: a time still to come is held back only within half
        an hour before it, whatever else is near"""
        self.set_server()
        db = self.db()
        self.opt_in("kim", "doses", ago=3 * 86400)
        def due(times, hm, typed=None, sent=None):
            for table in ("med_reminders", "med_doses", "notify_sent"):
                db.execute(f"DELETE FROM {table}")
            self.line(times=times)
            if typed:
                self.logged(D(0) + "T" + typed)
            self.phone(*([(f"{D(0)}T{sent}:00Z", MED, "taken", 1, "tablet", "Apple Health")] if sent else []))
            return notify.due_doses(db, now=self.at(hm) + 60)
        for how in ("typed", "sent"):
            for times, at, hm, want in ((("08:00", "20:00"), "06:30", "08:00", 1), (("08:00",), "07:29", "08:00", 1), (("08:00",), "07:30", "08:00", 0),
                                        (("06:00", "08:00"), "07:20", "08:00", 1), (("07:00", "08:00"), "07:31", "08:00", 0),
                                        (("07:30", "08:00"), "07:45", "08:00", 1), (("08:00", "20:00"), "09:50", "08:00", 0)):
                self.assertEqual(due(times, hm, **{how: at}), want, (how, times, at))

    def test_a_dose_logged_as_needed_and_sent_by_the_phone_too_holds_nothing_back(self):
        self.set_server()
        db = self.db()
        self.opt_in("kim", "doses", ago=3 * 86400)
        self.line(times=("08:00", "20:00"))
        due = lambda: (db.execute("DELETE FROM notify_sent"), notify.due_doses(db, now=self.at("08:01")))[1]   # noqa: E731
        self.phone((D(0) + "T07:36:00Z", MED, "taken", 1, "tablet", "Apple Health"))
        self.assertEqual(due(), 0, "the phone's alone")
        did = self.logged(D(0) + "T07:35", asneeded=True)
        self.assertEqual(due(), 1, "the same one, typed As needed")
        db.execute("DELETE FROM med_doses WHERE id=?", (did,))
        self.logged(D(0) + "T05:00", at=self.at("07:37"), asneeded=True)
        self.assertEqual(due(), 1, "typed at 07:37, with another time")

    def test_a_logged_doses_time_put_right_still_holds_its_reminder_back(self):
        self.set_server()
        db = self.db()
        self.opt_in("kim", "doses", ago=3 * 86400)
        def due(hm):
            db.execute("DELETE FROM notify_sent")
            return notify.due_doses(db, now=self.at(hm) + 60)
        def put_right(did, at, **kw):
            with dbm.transaction(db):
                med_log.change(db, self.pid, did, {"id": self.uid["kim"], "username": "kim"}, {**med_log.get(db, self.pid, did), **kw})
                db.execute("UPDATE med_doses SET changed=? WHERE id=?", (int(self.at(at)), did))
        self.line(times=("08:00", "10:00"))
        for slot in ("08:00", None):
            did = self.logged(D(0) + "T07:30", slot=slot)
            self.assertEqual(due("08:00"), 0)
            put_right(did, "07:50", t=D(0) + "T07:45")
            self.assertEqual(due("08:00"), 0, ("07:45, said at 07:50", slot))
            put_right(did, "07:50", t=D(0) + "T07:58")
            self.assertEqual(due("08:00"), 1, ("ahead of when it was put right too", slot))
            db.execute("DELETE FROM med_doses")
        # the phone's of when it was first logged is still that one, whenever its note was changed
        did = self.logged(D(0) + "T08:00", slot="08:00", at=self.at("09:40"))
        self.phone((D(0) + "T09:39:00Z", MED, "taken", 1, "tablet", "Apple Health"))
        put_right(did, "09:58", note="With food")
        self.assertEqual(due("10:00"), 1)

    def test_a_rows_dose_logged_on_another_clock_holds_back_one_soon_after_alone(self):
        """Last night's 19:00 in Los Angeles, marked taken from its row in London's morning, is already the new day there:
        tonight's is still said to be due. One logged on the line's own clock is its day's, however far ahead"""
        from zoneinfo import ZoneInfo
        self.set_server()
        db = self.db()
        self.opt_in("kim", "doses", ago=3 * 86400)
        la, london = "America/Los_Angeles", "Europe/London"
        self.line(times=("19:00",), tz=la)
        def due(hm, tz, status="taken"):
            """Whether 19:00 is said to be due, its row's dose logged at hm in Los Angeles by someone whose clock is tz"""
            for table in ("med_doses", "notify_sent"):
                db.execute(f"DELETE FROM {table}")
            there = datetime.fromtimestamp(self.at(hm, la), ZoneInfo(tz)).strftime("%Y-%m-%dT%H:%M")
            self.logged(there, status, slot="19:00", tz=tz)
            return notify.due_doses(db, now=self.at("19:00", la) + 60)
        for hm, tz, status, want in (("00:50", london, "taken", 1), ("00:50", london, "skipped", 1), ("16:59", london, "taken", 1), ("17:00", london, "taken", 0),
                                     ("18:50", london, "taken", 0), ("18:50", london, "late", 1), ("19:00", london, "late", 0), ("00:50", la, "taken", 0)):
            self.assertEqual(due(hm, tz, status), want, (hm, tz, status))

    def test_a_phones_dose_of_a_medication_typed_in_isnt_said_to_be_due(self):
        self.set_server()
        db = self.db()
        self.opt_in("kim", "doses", ago=3 * 86400)
        self.line(times=("08:00",))
        m = {**med_reminders.current(db, self.pid)[self.med], "key": "own:aa11aa11", "name": "Calmora"}
        m["spans"] = [{**x, "title": "Calmora 5 mg"} for x in m["spans"]]
        db.execute("UPDATE med_reminders SET body=?", (med_reminders._enc({**med_reminders.listing(db, self.pid)[0], "med": m["key"]}),))
        self.phone((D(0) + "T07:52:00Z", "Calmora 5 mg tablet", "taken", 1, "tablet", "Apple Health"))
        # weakened: stands in for a medication typed in; whose dose the phone's is, is what's tested
        with mock.patch.object(med_reminders, "current", return_value={m["key"]: m}):
            self.assertEqual(notify.due_doses(db, now=self.at("08:01")), 0)
            self.assertEqual(notify.due_doses(db, now=self.at("08:01", day=TODAY + timedelta(days=1))), 1)
            db.execute("DELETE FROM notify_sent")
            self.phone((D(0) + "T07:52:00Z", "Calmora 20 mg tablet", "taken", 1, "tablet", "Apple Health"))
            self.assertEqual(notify.due_doses(db, now=self.at("08:01")), 1, "another strength than the one scheduled")

    def test_a_schedule_moved_after_todays_dose_doesnt_remind_twice(self):
        """Over the app, 08:00 taken and its line moved to 09:00: 09:00 tells no one today, and does tomorrow"""
        self.set_server()
        db = self.db()
        self.opt_in("kim", "doses", ago=3 * 86400)
        rid = self.line(times=("08:00",))
        self.logged(D(0) + "T08:00", slot="08:00")
        path = f"/api/profiles/{self.pid}/medications/reminders"
        c = self.signed_in("kim")
        line = next(x for x in c.get(path).json()["reminders"] if x["id"] == rid)
        r = c.put(f"{path}/{rid}", headers=H, json={"med": self.med, "times": ["09:00"], "days": line["days"], "start": line["from"], "tz": "UTC", "was": line["rev"]})
        self.assertEqual((r.status_code, r.json().get("tomorrow")), (200, True), r.text)
        self.assertEqual(notify.due_doses(db, now=self.at("08:01")), 0)
        self.assertEqual(notify.due_doses(db, now=self.at("09:01")), 0)
        self.assertEqual(notify.due_doses(db, now=self.at("09:01", day=TODAY + timedelta(days=1))), 1)

    def test_a_dose_logged_before_its_notification_goes_drops_it(self):
        self.set_server()
        db = self.db()
        self.opt_in("kim", "doses", ago=3 * 86400)
        rid = self.line(times=("08:00",))
        self.assertEqual(notify.due_doses(db, now=self.at("08:01")), 1)
        self.ntfy.status = 500
        self.assertEqual(notify.run_queued(db), 0)
        self.ntfy.status = 200
        self.logged(D(0) + "T08:02", slot="08:00")
        state = lambda: db.execute("SELECT state FROM notify_sent ORDER BY id DESC LIMIT 1").fetchone()[0]   # noqa: E731
        self.assertEqual(notify.run_queued(db, now=dbm.now() + notify.BACKOFF[0]), 0)
        self.assertEqual((state(), len(self.ntfy.posts)), ("dropped", 1))
        self.assertEqual(notify.due_doses(db, now=self.at("08:01", day=TODAY + timedelta(days=1))), 1)
        med_reminders.change(db, self.pid, rid, {"id": self.uid["kim"], "username": "kim"}, paused=True)
        self.assertEqual(notify.run_queued(db), 0, "its line paused since")
        self.assertEqual(state(), "dropped")

    def test_paused_remind_me_off_and_as_needed_lines_notify_nothing(self):
        self.set_server()
        db = self.db()
        self.opt_in("kim", "doses", ago=3 * 86400)
        self.line(times=("08:00",), paused=True)
        self.line(times=("08:00",), on=False)
        self.line(asneeded=True, times=())
        self.assertEqual(notify.due_doses(db, now=self.at("08:01")), 0)
        self.opt_in("lee", "results")
        self.assertEqual(notify.due_doses(db, now=self.at("08:01")), 0)
        self.line(times=("08:00",))   # one that reminds, of a medication the records no longer have, or say stopped
        with mock.patch.object(med_reminders, "current", return_value={}):
            self.assertEqual(notify.due_doses(db, now=self.at("08:01")), 0)
        stopped = {self.med: {**med_reminders.current(db, self.pid)[self.med], "stop": D(-1)}}
        with mock.patch.object(med_reminders, "current", return_value=stopped):
            self.assertEqual(notify.due_doses(db, now=self.at("08:01")), 0)
        self.assertEqual(notify.due_doses(db, now=self.at("08:01")), 1)

    def test_nothing_is_due_after_stopped_taking_was_pressed(self):
        """Pressed at midday for today: the evening's tells no one, a morning's not yet sent goes; a stop given days ahead
        keeps its last day's, also once its note was edited that day; Undo brings them back"""
        self.set_server()
        db = self.db()
        self.opt_in("kim", "doses", ago=3 * 86400)
        self.line(times=("11:50", "20:00"))
        who = {"id": self.uid["kim"], "username": "kim"}
        self.addCleanup(lambda: (db.execute("DELETE FROM med_entries WHERE profile_id=?", (self.pid,)), records._bump(db, self.pid)))
        def stop(day, pressed):
            db.execute("DELETE FROM med_entries WHERE profile_id=?", (self.pid,))
            records._bump(db, self.pid)
            with mock.patch.object(dbm, "now", return_value=int(pressed)), dbm.transaction(db):   # weakened: the moment it's pressed
                return medications.mark_stopped(db, self.pid, who, self.med, day)
        was = stop(D(0), self.at("12:00"))
        self.assertEqual(notify.due_doses(db, now=self.at("20:01")), 0)
        self.assertEqual(notify.due_doses(db, now=self.at("12:01")), 1, "11:50, before it was pressed")
        with dbm.transaction(db):
            medications.put_taking(db, self.pid, who, self.med, was)
        self.assertEqual(notify.due_doses(db, now=self.at("20:01")), 1, "Undo")
        db.execute("DELETE FROM notify_sent")
        stop(D(0), self.at("12:00", day=TODAY - timedelta(days=4)))
        listed = medications.record_listed(db, self.pid, self.med)
        with dbm.transaction(db):
            medications.set_change(db, self.pid, who, self.med, listed, fields={"stop": D(0), "status": "Stopped", "note": "With food (fictional)"})
        self.assertEqual(notify.due_doses(db, now=self.at("20:01")), 1, "the last day of a course")

    def test_stopped_taking_counts_from_its_press_on_a_line_of_another_clock(self):
        """Pressed at 02:00 in UTC for that day, still the day before by a Los Angeles line's clock: neither its 20:00 of that
        evening nor its 10:00 of the day is reminded; pressed the day before the stop, each is. The day is told by their zone."""
        from zoneinfo import ZoneInfo
        self.set_server()
        db = self.db()
        la, who = "America/Los_Angeles", {"id": self.uid["kim"], "username": "kim"}
        self.opt_in("kim", "doses", ago=3 * 86400)
        self.line(times=("10:00", "20:00"), tz=la)
        gone = lambda: (db.execute("DELETE FROM med_entries WHERE profile_id=?", (self.pid,)), db.execute("DELETE FROM notify_sent"), records._bump(db, self.pid))   # noqa: E731
        self.addCleanup(gone)
        eve = TODAY - timedelta(days=1)
        for at, zone, want in ((self.at("02:00"), "UTC", 0), (self.at("20:00", day=eve), "Asia/Tokyo", 0), (self.at("20:00", day=eve), "UTC", 1)):
            with self.subTest(at=at, zone=zone):
                gone()
                with mock.patch.object(dbm, "now", return_value=int(at)), dbm.transaction(db):   # weakened: the moment it's pressed
                    medications.mark_stopped(db, self.pid, who, self.med, D(0), zone=ZoneInfo(zone))
                self.assertEqual([notify.due_doses(db, now=self.at(t, la, d)) for t, d in (("20:01", eve), ("10:01", TODAY))], [want] * 2)

    def test_no_dose_is_due_between_the_times_it_was_taken(self):   # #1161
        self.set_server()
        db = self.db()
        self.opt_in("kim", "doses", ago=3 * 86400)
        self.line(times=("08:00",))
        m = med_reminders.current(db, self.pid)[self.med]

        def taken(again):   # stopped five days ago, started again on that day
            first = {**m["spans"][0], "to": D(-5), "open": False, "stopped": True}
            return {self.med: {**m, "stop": None, "spans": [first, {**first, "from": D(again), "to": None, "open": True, "stopped": False, "again": True}]}}
        with mock.patch.object(med_reminders, "current", return_value=taken(2)):
            self.assertEqual(notify.due_doses(db, now=self.at("08:01")), 0, "between the times it was taken: none due")
        with mock.patch.object(med_reminders, "current", return_value=taken(0)):
            self.assertEqual(notify.due_doses(db, now=self.at("08:01")), 1, "started again today: due")

    def test_a_medication_listed_until_9999_and_one_profile_that_cant_be_read_hold_back_nobodys(self):
        """Some systems write "no end" as 9999-12-31: a medication's earlier strength listed until then, beside a later one,
        is due as any other. And where one profile's records can't be worked out, the others' doses are still made."""
        self.set_server()
        db = self.db()
        pid = prof.create_profile(db, "Far end (fictional)", owner_id=self.uid["kim"])
        self.addCleanup(prof.delete_profile, db, pid)
        rows = [("Laterol 5 mg tablet", D(-200), "9999-12-31"), ("Laterol 10 mg tablet", D(-20), None)]
        with dbm.transaction(db):
            records.store(db, pid, {"labs": [], "costs": [], "events": [{"id": i, "k": "med", "t": t, "title": n} for i, (n, t, _) in enumerate(rows, 1)],
                                    "details": {str(i): {"type": "med", "instructions": "One daily", "status": "Active", **({"end": e} if e else {})} for i, (_, _, e) in enumerate(rows, 1)}}, "dataset")
        (key,) = med_reminders.current(db, pid)
        self.opt_in("kim", "doses", ago=3 * 86400)
        self.opt_in("kim", "doses", pid=pid, ago=3 * 86400)
        self.line(times=("08:00", "20:00"))
        r = med_reminders.check(db, pid, key, ["08:00", "20:00"], list(med_reminders.DAYS), D(-10), None, "UTC", amounts=[{"amount": 1, "unit": "tablet"}] * 2)
        med_reminders.add(db, pid, {"id": self.uid["kim"], "username": "kim"}, r, active=True)
        self.assertEqual(notify.due_doses(db, now=self.at("08:01")), 2)
        real = notify._dose_times
        broken = mock.patch.object(notify, "_dose_times", side_effect=lambda db, p, *a: 1 / 0 if p == self.pid else real(db, p, *a))   # weakened: stands in for records that can't be worked out; the other profile's dose is what's tested
        with broken, self.assertLogs(notify.log, "ERROR") as said:
            self.assertEqual(notify.due_doses(db, now=self.at("20:01")), 1)
        self.assertIn("ZeroDivisionError", said.output[0])
        self.assertNotIn("Laterol", str(said.output))

    def test_no_dose_is_due_before_its_medication_starts(self):   # #1412
        self.set_server()
        db = self.db()
        self.opt_in("kim", "doses", ago=3 * 86400)
        self.line(times=("08:00",))   # from 30 days ago
        m = med_reminders.current(db, self.pid)[self.med]
        with mock.patch.object(med_reminders, "current", return_value={self.med: {**m, "start": "2031-01-01"}}):   # weakened: stands in for a medication with a given start; the schedule logic is what's tested
            self.assertEqual(notify.due_doses(db, now=self.at("08:01")), 0, "it starts in 2031: none due before")
        with mock.patch.object(med_reminders, "current", return_value={self.med: {**m, "start": D(0)}}):   # weakened: stands in for a medication with a given start; the schedule logic is what's tested
            self.assertEqual(notify.due_doses(db, now=self.at("08:01")), 1, "started today: due")

    def test_times_before_the_opt_in_and_in_the_lines_zone(self):
        self.set_server()
        db = self.db()
        self.opt_in("kim", "doses")   # just now
        self.line(times=("08:00",), tz="America/Chicago")
        self.assertEqual(notify.due_doses(db, now=self.at("08:01", tz="America/Chicago") - 86400), 0, "before the opt-in")
        db.execute("UPDATE notify_optins SET created=created-?", (3 * 86400,))
        self.assertEqual(notify.due_doses(db, now=self.at("08:01", tz="UTC")), 0, "08:00 is Chicago's, not UTC's")
        self.assertEqual(notify.due_doses(db, now=self.at("08:01", tz="America/Chicago")), 1)

    def test_a_line_without_a_zone_uses_the_persons(self):
        self.set_server()
        db = self.db()
        settings.put(db, "dates.timeZone", "Asia/Tokyo", uid=self.uid["kim"])
        self.addCleanup(lambda: settings.clear(dbm.connect(), ["dates.timeZone"], "user", uid=self.uid["kim"]))
        self.opt_in("kim", "doses", ago=3 * 86400)
        self.line(times=("08:00",), tz="")
        self.assertEqual(notify.due_doses(db, now=self.at("08:01", tz="UTC")), 0)
        self.assertEqual(notify.due_doses(db, now=self.at("08:01", tz="Asia/Tokyo")), 1)

    def test_the_same_clock_time_in_two_zones_is_two_doses(self):   # #1572
        """A line at 08:00 New York and one at 08:00 Los Angeles: each dose notified, at its own moment. A dose
        notified just before an upgrade, under the key of before (its day and clock time), isn't notified again after
        it; the other zone's 08:00, three hours on, still is."""
        self.set_server()
        db = self.db()
        self.opt_in("kim", "doses", ago=3 * 86400)
        self.line(times=("08:00",), tz="America/New_York")
        db.execute("INSERT INTO notify_sent(key, user_id, profile_id, kind, next_at, created, state) VALUES(?, ?, ?, 'doses', ?, ?, 'sent')",
                   (f"doses:{self.pid}:{TODAY.isoformat()}:08:00:{self.uid['kim']}", self.uid["kim"], self.pid,
                    int(self.at("08:00", tz="America/New_York")) + 20, int(self.at("08:00", tz="America/New_York")) + 20))
        self.assertEqual(notify.due_doses(db, now=self.at("08:01", tz="America/New_York")), 0, "notified before the upgrade: not again")
        self.line(times=("08:00",), tz="America/Los_Angeles")
        self.assertEqual(notify.due_doses(db, now=self.at("08:01", tz="America/Los_Angeles")), 1, "Los Angeles' 08:00: its own")
        db.execute("DELETE FROM notify_sent")
        self.assertEqual(notify.due_doses(db, now=self.at("08:01", tz="America/New_York")), 1, "New York's 08:00")
        self.assertEqual(notify.due_doses(db, now=self.at("08:01", tz="America/Los_Angeles")), 1, "and Los Angeles', three hours on")
        self.assertEqual(notify.due_doses(db, now=self.at("08:02", tz="America/Los_Angeles")), 0, "each made once")

    # ------------------------------------------------------------ retries
    def test_retried_then_logged_in_install_activity_without_its_words(self):
        self.set_server()
        db = self.db()
        self.opt_in("kim", "results")
        with dbm.transaction(db):
            notify.new_results(db, self.pid, 50)
        self.ntfy.status = 500
        now = dbm.now()
        for i in range(notify.TRIES):
            self.assertEqual(notify.run_queued(db, now=now), 0)
            r = db.execute("SELECT state, tries, next_at FROM notify_sent WHERE key LIKE 'results:50:%'").fetchone()
            self.assertEqual(r["tries"], i + 1)
            if i < notify.TRIES - 1:
                self.assertEqual((r["state"], r["next_at"]), ("queued", now + notify.BACKOFF[i]))
                self.assertEqual(notify.run_queued(db, now=now), 0, "not again before its next try")
                now = r["next_at"]
        self.assertEqual(r["state"], "failed")
        self.assertEqual(len(self.ntfy.posts), notify.TRIES)
        (e,) = [e for e in activity.for_accounts(db) if e["action"] == "notify.fail"]
        self.assertEqual(e["actor"], activity.NOTIFICATIONS)
        self.assertEqual(e["detail"], {"kind": "results", "tries": notify.TRIES, "why": "The notification server answered 500."})
        self.assertNotIn("Ben", json.dumps(e))
        # one that goes through after a failure
        self.ntfy.status = 200
        with dbm.transaction(db):
            notify.new_results(db, self.pid, 51)
        self.ntfy.status = 503
        notify.run_queued(db)
        self.ntfy.status = 200
        self.assertEqual(notify.run_queued(db, now=dbm.now() + notify.BACKOFF[0]), 1)

    def test_the_server_taken_away_drops_whats_queued(self):
        self.set_server()
        db = self.db()
        self.opt_in("kim", "results")
        with dbm.transaction(db):
            notify.new_results(db, self.pid, 60)
        settings.clear(db, ["notify.url"], "install")
        self.assertEqual(notify.run_queued(db), 0)
        self.assertEqual(db.execute("SELECT state FROM notify_sent WHERE key LIKE 'results:60:%'").fetchone()[0], "dropped")
        self.assertEqual(self.ntfy.posts, [])

    # ------------------------------------------------------------ outside connections
    def test_listed_under_outside_connections(self):
        self.set_server()
        notify.topic(self.db(), self.uid["kim"])
        notify.send(self.db(), "test", self.uid["kim"], p=notify.permit(self.db()))
        host = self.ntfy.host
        ada, kim = self.signed_in("ada"), self.signed_in("kim")
        v = ada.get("/api/outside").json()
        self.assertIn(host, v["may_contact"])
        self.assertEqual(v["notifications"]["hosts"], [host])
        self.assertEqual([c["host"] for c in v["notifications"]["contacts"]], [host])
        self.assertEqual(kim.get("/api/outside").json()["notifications"]["hosts"], [host], "everyone sees where they'd go")

    # ------------------------------------------------------------ no health details
    def test_only_the_allowed_words_ever_reach_a_payload(self):
        """Every notification any test sent, and each kind's as made: one of the allowed texts with the profile's name,
        and none of the records' words."""
        self.set_server()
        db = self.db()
        self.opt_in("kim", "results")
        self.opt_in("kim", "doses", ago=3 * 86400)
        self.line(times=("08:00",))
        with dbm.transaction(db):
            notify.new_results(db, self.pid, 70)
        notify.due_doses(db, now=self.at("08:01"))
        notify.run_queued(db)
        notify.send(db, "test", self.uid["kim"])
        allowed = {notify.message(k, "Ben") for k in notify.TEXTS}
        posts = self.all_posts + self.ntfy.posts
        self.assertGreaterEqual(len(self.ntfy.posts), 3)
        for p in posts:
            self.assertIn(p["body"], allowed)
            said = words_of(p)
            for w in RECORD_WORDS:
                self.assertNotIn(w, said)
        for k in notify.TEXTS:
            body, headers = notify.request(db, k, "Ben")
            self.assertEqual(set(headers) - {"Authorization"}, {"Title", "Content-Type", "Click"})
            self.assertFalse(any(w in body.decode().lower() for w in RECORD_WORDS))
        with self.assertRaises(ValueError):
            notify.message("labs", "Ben")
        self.assertEqual(notify.message("results", "  Ben\n\tExample " + "x" * 100), "Sanguity: new records for Ben Example " + "x" * 48)   # (#1670) decision 9  # owner OK 2026-12-19


    def test_the_token_may_come_from_a_file(self):
        """#1158 (opt-in): NOTIFY_TOKEN_FILE, a Docker secret, as NOTIFY_TOKEN: it wins, read at each use (rotated, the new
        one is sent), named on the page as the variable that sets it; a file that can't be read is as if unset."""
        self.set_server()
        db = self.db()
        path = os.path.join(TMP, "notify-token")
        with open(path, "w") as f:
            f.write("tk_from_a_file_one\n")
        with mock.patch.dict(os.environ, {"NOTIFY_TOKEN_FILE": path}):
            self.assertEqual(notify.token_source(db), "environment")
            self.assertEqual(notify.request(db, "test", claim=True)[1]["Authorization"], "Bearer tk_from_a_file_one")
            with open(path, "w") as f:
                f.write("tk_from_a_file_two")
            self.assertEqual(notify.request(db, "test", claim=True)[1]["Authorization"], "Bearer tk_from_a_file_two")
            os.unlink(path)
            self.assertIsNone(notify.token_source(db))

    def told(self):
        """(whats-new 4) each post as (its topic, its body), sorted; each with Title "Sanguity", Click the install's address
        and no header but WIRE's (no token is set in these tests)."""
        for p in self.ntfy.posts:
            self.assertLessEqual(set(p["headers"]), WIRE, p["headers"])
            self.assertEqual((p["headers"]["Title"], p["headers"]["Click"]), ("Sanguity", ORIGIN))
        return sorted((p["path"], p["body"]) for p in self.ntfy.posts)

    def test_an_upload_kim_saved_tells_lee_and_not_kim(self):   # (#1670, whats-new 4) jobs._save: an upload, a Health Link, a first pull
        self.set_server()
        self.opt_in("kim", "results")
        self.opt_in("lee", "results")
        self.keep_imports()
        db, kim = self.db(), self.uid["kim"]
        up = uploads.create(db, self.pid, kim)
        uploads.add_file(db, self.pid, up, "labs.csv", io.BytesIO(LABS_CSV.encode()))
        uploads.finish(db, self.pid, up)
        jid = jobs.submit(db, self.pid, up, kim)   # (no worker in this module: run() reads it, then saves it)
        jobs.run(jid)
        self.assertEqual(db.execute("SELECT state FROM jobs WHERE id=?", (jid,)).fetchone()[0], "preview")
        jobs.confirm(db, self.pid, jid, kim)
        jobs.run(jid)
        self.assertEqual(db.execute("SELECT state FROM jobs WHERE id=?", (jid,)).fetchone()[0], "done")
        self.assertEqual(notify.run_queued(db), 1)
        self.assertEqual(self.told(), [(self.topic("lee"), "Sanguity: new records for Ben")])

    def test_records_kim_typed_in_tell_lee_and_not_kim(self):   # (#1670, whats-new 4) routes_manual
        self.set_server()
        self.opt_in("kim", "results")
        self.opt_in("lee", "results")
        self.keep_imports()
        r = self.signed_in("kim").post(f"/api/profiles/{self.pid}/manual", headers=H, json={"save": True, "rows": [
            {"date": D(-1), "time": "08:00", "test": "Fictional ferritin", "value": "9", "unit": "ng/mL", "range": "15-150"}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(notify.run_queued(self.db()), 1)
        self.assertEqual(self.told(), [(self.topic("lee"), "Sanguity: new records for Ben")])

    def test_the_command_lines_import_tells_everyone_who_wants_it(self):   # (#1670, whats-new 4) manage import
        self.set_server()
        self.opt_in("kim", "results")
        self.opt_in("lee", "results")
        folder = tempfile.mkdtemp(dir=TMP)
        with open(os.path.join(folder, "data.json"), "w", encoding="utf-8") as f:
            json.dump(RECORDS, f)   # Ben's own records again: the import replaces them with the same
        manage.run(["import", str(self.pid), folder, "--yes"])
        self.assertEqual(notify.run_queued(self.db()), 2)
        self.assertEqual(self.told(), sorted([(self.topic("kim"), "Sanguity: new records for Ben"),
                                              (self.topic("lee"), "Sanguity: new records for Ben")]))


class EveryImport(unittest.TestCase):
    """(#1670, whats-new 4) Every function in server/ that stores an import (records.store, or a dataset or an export
    loaded: import_dataset, import_archive) calls notify.imported, but those EXEMPT, each for its reason (Owner question 4)."""
    EXEMPT = {("demo.py", "add"): "the demo's fictional records, into a profile only its adder is on",
              ("demo.py", "reset"): "demo mode's reset: the same fictional records again",
              ("export.py", "_import_archive"): "manage's import, which calls it, notifies",
              ("profiles.py", "import_dataset"): "its callers notify, or are exempt",
              ("profiles.py", "sync_build"): "the setup build's rebuild: never news (whats-new 1, Owner question 5)",
              ("profiles.py", "migrate_files"): "a start moving a data.json from before schema 10 into the tables",
              ("phone_try.py", "tried"): "a trial for the review's words, undone in the same transaction: jobs.py's save notifies",
              ("sync.py", "remove_kind"): "a removal brings nothing"}
    STORES = ("import_dataset", "import_archive")

    def stores(self, fn):
        return any((isinstance(n, ast.Attribute) and (n.attr in self.STORES or (n.attr == "store" and isinstance(n.value, ast.Name)
                                                                                 and n.value.id == "records")))
                   or (isinstance(n, ast.Name) and n.id in self.STORES) for n in ast.walk(fn))

    def test_every_import_stored_notifies(self):
        found, missing = set(), []
        server = os.path.join(ROOT, "server")
        for path in sorted(glob.glob(os.path.join(server, "**", "*.py"), recursive=True)):
            with open(path, encoding="utf-8") as f:
                text = f.read()
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and self.stores(node):
                    where = (os.path.relpath(path, server), node.name)
                    found.add(where)
                    if where not in self.EXEMPT and "notify.imported(" not in (ast.get_source_segment(text, node) or ""):
                        missing.append(where)
        self.assertEqual(missing, [], "an import stored without notify.imported: someone who turned New records on isn't told")
        self.assertLessEqual(set(self.EXEMPT), found)
        self.assertGreaterEqual(len(found), 13, sorted(found))


# (#1667, refill 7) Fictorin's 30 days from 25 days ago end in 5 (7 days before: begun); Examplomab's from 5 days ago in 25
REFILLS = {"built": "2026-11-01T00:00:00+00:00", "source": "fictional supplies",
           "events": [{"id": 1, "t": D(-200), "k": "med", "title": "Fictorin 10 mg tablet", "sub": ""},
                      {"id": 2, "t": D(-25), "k": "rx", "title": "FICTORIN 10MG TAB", "sub": "Pharmacy fill"},
                      {"id": 3, "t": D(-200), "k": "med", "title": "Examplomab 2 mg", "sub": ""},
                      {"id": 4, "t": D(-5), "k": "rx", "title": "EXAMPLOMAB 2MG", "sub": "Pharmacy fill"}],
           "details": {"1": {"type": "med", "instructions": "One tablet by mouth, with breakfast"},
                       "2": {"type": "med", "daysSupply": 30, "quantity": "30 TAB", "pharmacy": "Corner Pharmacy (fictional)"},
                       "3": {"type": "med", "instructions": "One by mouth"},
                       "4": {"type": "claim", "status": "Paid", "daysSupply": 30}},
           "labs": [], "costs": []}
REFILL_WORDS = ("fictorin", "examplomab", "10 mg", "2 mg", "tablet", "tab", "breakfast", "corner", "30")
RPW = {"ada7": "amber compass willow ridge", "noor": "harbor velvet cobalt lantern", "ravi": "orchid summit pebble ferry"}


class Refills(unittest.TestCase):
    """(#1667, refill 7) Running low: opt-in per profile, Say which medication beside it, generic words by default,
    a medication's name only for someone who ticked Say which medication (never in the key or any column)."""

    @classmethod
    def setUpClass(cls):
        db = _ready()
        cls.uid = {n: accounts.create(db, n, is_admin=n == "ada7", password=pw)[0] for n, pw in RPW.items()}
        db.execute("UPDATE users SET totp_secret=? WHERE id=?", (crypto.enc(twofactor.new_secret()), cls.uid["ada7"]))
        cls.pid = prof.create_profile(db, "Ines (fictional)", owner_id=cls.uid["noor"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (cls.uid["ravi"], cls.pid))
        with dbm.transaction(db):
            records.store(db, cls.pid, REFILLS, "dataset")
        db.close()
        cls.ntfy = FakeNtfy()
        cls.all_posts = []

    @classmethod
    def tearDownClass(cls):
        cls.ntfy.stop()

    def setUp(self):
        self.ntfy.posts, self.ntfy.status = [], 200
        main.sec.throttle._fails.clear()
        db = dbm.connect()
        for t in ("notify_optins", "notify_sent", "notify_topics", "med_reminders", "med_supply", "outside_contacts"):
            db.execute(f"DELETE FROM {t}")
        db.execute("DELETE FROM meta WHERE k IN (?, ?, ?)", (notify.TOKEN_META, notify.ENV_META, notify.TOPICS_META))
        notify._tested.clear()
        notify._refills_seen.clear()
        settings.clear(db, ["notify.url"], "install")
        db.close()

    def tearDown(self):
        self.all_posts.extend(self.ntfy.posts)

    db = Notify.db
    signed_in = Notify.signed_in
    set_server = Notify.set_server
    bodies = Notify.bodies
    at = staticmethod(Notify.at)

    def opt_in(self, name, kind, pid=None):
        notify.choose(self.db(), self.uid[name], pid or self.pid, kind, True)

    def remind(self, pid=None, **own):
        own = own or {"fictorin": {}, "examplomab": {}}
        db = self.db()
        with dbm.transaction(db):
            for key, extra in own.items():
                med_supply.put(db, pid or self.pid, {"id": self.uid["noor"], "username": "noor"},
                               med_supply.clean({"med": key, "remind": True, **extra}))

    def posts_to(self, name):
        t = "/" + notify.topic(self.db(), self.uid[name])
        return [p["body"] for p in self.ntfy.posts if p["path"] == t]

    def test_say_which_medication_only_beside_running_low(self):
        self.set_server()
        noor = self.signed_in("noor")
        put = lambda kind, on: noor.put("/api/me/notify", json={"profile": self.pid, "kind": kind, "on": on}, headers=H)   # noqa: E731
        mine = lambda: {p["id"]: p for p in noor.get("/api/me/notify").json()["profiles"]}[self.pid]   # noqa: E731
        r = put("refills_named", True)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, "Turn on Running low for this profile first."))
        self.assertEqual(put("refills", True).status_code, 200)
        self.assertEqual(put("refills_named", True).status_code, 200)
        self.assertEqual({k: mine()[k] for k in ("results", "doses", "refills", "refills_named")},
                         {"results": False, "doses": False, "refills": True, "refills_named": True})
        self.assertEqual(put("refills", False).status_code, 200)
        self.assertEqual((mine()["refills"], mine()["refills_named"]), (False, False), "off with it")
        log = [(e["detail"]["kind"], e["detail"]["on"]) for e in activity.for_profile(self.db(), self.pid, action="notify")]
        self.assertEqual(sorted(log), [("refills", False), ("refills", True), ("refills_named", True)],
                         "one entry a change; Say which medication's end rides with Running low's")
        self.assertEqual(put("labs", True).status_code, 400)
        with self.assertRaises(ValueError):
            notify.choose(self.db(), self.uid["ravi"], self.pid, "refills_named", True)

    def test_the_words_name_a_medication_only_for_say_which_medication(self):
        self.assertEqual(notify.message("refills", "Ines"), "Sanguity: a supply is running low for Ines")
        self.assertEqual(notify.message("refills_named", "Ines", "Fictorin 10 mg tablet"),
                         "Sanguity: Fictorin 10 mg tablet is running low for Ines")
        self.assertEqual(notify.message("refills_named", "Ines", "Fic\u202etorin\x07 " + "x" * 100),
                         "Sanguity: Fictorin " + "x" * 51 + " is running low for Ines", "cleaned, cut to 60")
        self.assertEqual(notify.message("refills_named", "Ines", " \u202e\x1b "),
                         "Sanguity: a supply is running low for Ines", "no name left: generic")
        self.assertEqual(notify.message("refills_named", "Ines"), "Sanguity: a supply is running low for Ines")
        for kind in ("doses", "results", "refills", "test"):
            with self.assertRaises(ValueError):
                notify.message(kind, "Ines", "Fictorin")
        bad = re.compile(r"\btake\b|should|must|need to|overdue|missed|refill now|\bdue\b", re.I)
        self.assertEqual([t for k, t in notify.TEXTS.items() if k.startswith("refills") and bad.search(t)], [])

    def _member_again(self):
        db = dbm.connect()
        db.execute("INSERT OR IGNORE INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (self.uid["ravi"], self.pid))
        db.close()

    def fresh(self):
        db = self.db()
        pid = prof.create_profile(db, "Ines (fictional)", owner_id=self.uid["noor"])
        with dbm.transaction(db):
            records.store(db, pid, REFILLS, "dataset")
        self.remind(pid=pid, fictorin={})
        self.opt_in("noor", "refills", pid=pid)
        return pid

    def test_the_admin_sees_every_word(self):   # owner OK 2026-12-19 (Question 7)
        self.set_server()
        texts = self.signed_in("ada7").get("/api/settings/install/notify").json()["texts"]
        self.assertEqual(texts[-2:], ["Sanguity: a supply is running low for Ben",
                                      "Sanguity: ‹medication› is running low for Ben (only to someone who ticked Say which medication)"])

    def test_one_on_its_day_from_nine_once(self):   # design §7: "one notification on the lead day after 09:00, none twice"
        self.set_server()
        self.remind()
        self.opt_in("noor", "refills"); self.opt_in("ravi", "refills")
        db = self.db()
        self.assertEqual(notify.due_refills(db, now=self.at("08:59")), 0, "no night pings")
        self.assertEqual(notify.due_refills(db, now=self.at("09:01")), 2, "Fictorin's, for each of them; Examplomab's days before haven't begun")
        notify._refills_seen.clear()
        self.assertEqual(notify.due_refills(db, now=self.at("09:30")), 0, "made once: again (a restart) makes none")
        self.assertEqual(notify.run_queued(db), 2)
        self.assertEqual(self.bodies(), ["Sanguity: a supply is running low for Ines (fictional)"] * 2)
        self.assertEqual(notify.due_refills(db, now=self.at("09:01", day=TODAY + timedelta(days=18))), 2, "Examplomab's, 7 days before its end")

    def test_the_key_names_no_medication(self):
        self.set_server()
        self.remind(fictorin={})
        self.opt_in("noor", "refills")
        db = self.db()
        notify.due_refills(db, now=self.at("09:01"))
        (key,) = [r[0] for r in db.execute("SELECT key FROM notify_sent WHERE kind='refills'")]
        self.assertRegex(key, rf"^refills:{self.pid}:[0-9a-f]{{16}}:{D(5)}:{self.uid['noor']}$")
        self.assertEqual(key.split(":")[2], notify._refill_tag(db, "fictorin"))
        self.assertNotIn("fictorin", key)

    def test_say_which_medication_names_it_for_that_person_alone(self):
        self.set_server()
        self.remind(fictorin={})
        for n in ("noor", "ravi"):
            self.opt_in(n, "refills")
        self.opt_in("noor", "refills_named")
        db = self.db()
        notify.due_refills(db, now=self.at("09:01"))
        notify.run_queued(db)
        self.assertEqual((self.posts_to("noor"), self.posts_to("ravi")),
                         (["Sanguity: Fictorin 10 mg tablet is running low for Ines (fictional)"],
                          ["Sanguity: a supply is running low for Ines (fictional)"]))
        # unticked before it goes: the generic words (the choice read as it's sent)
        db.execute("DELETE FROM notify_sent"); notify._refills_seen.clear(); self.ntfy.posts = []
        notify.due_refills(db, now=self.at("09:05"))
        notify.choose(db, self.uid["noor"], self.pid, "refills_named", False)
        notify.run_queued(db)
        self.assertEqual(self.posts_to("noor"), ["Sanguity: a supply is running low for Ines (fictional)"])
        self.ntfy.posts = []   # (kept out of this class's all_posts: the allowed-words test below checks the generic ones)

    def test_none_without_remind_me_the_opt_in_or_the_access(self):
        self.set_server()
        db = self.db()
        self.opt_in("noor", "refills")
        self.remind(fictorin={"remind": False}, examplomab={"remind": False})

        def never(*_a, **_k):
            raise AssertionError("counted")
        with mock.patch.object(supply, "estimate", never):   # weakened: only the count is replaced, by a guard that fails if called; due_refills runs as it is
            self.assertEqual(notify.due_refills(db, now=self.at("09:01")), 0, "no Remind me: nothing counted")
        self.remind(fictorin={"off": True})
        notify._refills_seen.clear()
        self.assertEqual(notify.due_refills(db, now=self.at("09:01")), 0, "not counted")
        self.remind()
        db.execute("DELETE FROM notify_optins"); notify._refills_seen.clear()
        self.opt_in("noor", "doses")
        self.assertEqual(notify.due_refills(db, now=self.at("09:01")), 0, "no Running low opt-in")
        self.opt_in("ravi", "refills")
        db.execute("DELETE FROM memberships WHERE user_id=? AND profile_id=?", (self.uid["ravi"], self.pid))
        self.addCleanup(self._member_again)   # (INSERT the viewer row back, as Notify's #1571 test)
        notify._refills_seen.clear()
        self.assertEqual(notify.due_refills(db, now=self.at("09:01")), 0, "no access")
        settings.clear(db, ["notify.url"], "install"); notify._refills_seen.clear()
        self.assertEqual(notify.due_refills(db, now=self.at("09:01")), 0, "no server")

    def test_counted_at_most_once_an_hour(self):   # design §5.6, Ruling 4
        self.set_server()
        self.remind(fictorin={})
        self.opt_in("noor", "refills")
        db = self.db()
        with mock.patch.object(supply, "estimate", wraps=supply.estimate) as counted:   # weakened: counts the calls; the real count runs
            notify.due_refills(db, now=self.at("09:01"))
            notify.due_refills(db, now=self.at("09:31"))
            self.assertEqual(counted.call_count, 1, "within the hour, nothing changed")
            notify.due_refills(db, now=self.at("10:02"))
            self.assertEqual(counted.call_count, 2, "an hour on")
            self.remind(examplomab={})   # (bumps the records' revision)
            notify.due_refills(db, now=self.at("10:03"))
            self.assertEqual(counted.call_count, 3, "the records changed: at once")
            self.opt_in("ravi", "refills")
            notify.due_refills(db, now=self.at("10:04"))
            self.assertEqual(counted.call_count, 4, "someone new wants them: at once")

    def test_a_new_end_day_makes_one_more(self):   # design §7; Question 2
        self.set_server()
        pid = self.fresh()
        db = self.db()
        self.assertEqual(notify.due_refills(db, now=self.at("09:01")), 1)
        with dbm.transaction(db):   # a 4-day fill yesterday: carried min(6, 4), its end D(7), its days before begun
            records.store(db, pid, {**REFILLS, "source": "fictional refill",
                                    "events": [{"id": 1, "t": D(-1), "k": "rx", "title": "FICTORIN 10MG TAB", "sub": "Pharmacy fill"}],
                                    "details": {"1": {"type": "claim", "status": "Paid", "daysSupply": 4}}}, "dataset")
        self.assertEqual(supply.estimate(db, pid, TODAY)["fictorin"]["end"], D(7))
        self.assertEqual(notify.due_refills(db, now=self.at("09:02")), 1, "a new end day: one more")
        self.assertEqual(notify.due_refills(db, now=self.at("11:00")), 0)

    def test_not_made_again_while_its_end_is_to_come(self):   # Ruling 6: kept past the 7-day purge
        self.set_server()
        self.remind(examplomab={"lead": 30})   # end D(25), 30 days before: begun
        self.opt_in("noor", "refills")
        db = self.db()
        self.assertEqual(notify.due_refills(db, now=self.at("09:01")), 1)
        notify.run_queued(db)
        notify.run_queued(db, now=int(self.at("09:01", day=TODAY + timedelta(days=8))))   # the purge of done rows over a week old
        self.assertEqual(db.execute("SELECT COUNT(*) FROM notify_sent WHERE kind='refills'").fetchone()[0], 1, "kept")
        self.assertEqual(notify.due_refills(db, now=self.at("09:01", day=TODAY + timedelta(days=8))), 0)
        notify.run_queued(db, now=int(self.at("09:01", day=TODAY + timedelta(days=63))))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM notify_sent WHERE kind='refills'").fetchone()[0], 0, "gone once its end has long passed")

    def test_dropped_after_a_day(self):
        self.set_server()
        self.remind(fictorin={})
        self.opt_in("noor", "refills")
        db = self.db()
        notify.due_refills(db, now=self.at("09:01"))
        created = db.execute("SELECT created FROM notify_sent WHERE kind='refills'").fetchone()[0]
        self.assertEqual(notify.run_queued(db, now=created + notify.REFILL_LATE + 1), 0)
        self.assertEqual(db.execute("SELECT state FROM notify_sent WHERE kind='refills'").fetchone()[0], "dropped")
        self.assertEqual(self.ntfy.posts, [])

    def refill(self):
        return [tuple(r) for r in self.db().execute("SELECT state, tries FROM notify_sent WHERE kind='refills' ORDER BY id")]

    def tick(self, day=0, hm="09:01", tries=1):
        """One look on a day (from today) at a time: (made, sent), its sends tried so many times over, BACKOFF apart."""
        db, now = self.db(), self.at(hm, day=TODAY + timedelta(days=day))
        db.execute("UPDATE notify_sent SET next_at=0 WHERE state='queued'")   # (made on the real clock: due on this one's)
        made, sent = notify.due_refills(db, now=now), 0
        db.execute("UPDATE notify_sent SET next_at=0, created=MIN(created, ?) WHERE state='queued'", (int(now),))
        for i in range(tries):
            sent += notify.run_queued(db, now=int(now) + sum(notify.BACKOFF[:i]))
        return made, sent

    def test_one_that_failed_is_tried_again_the_next_day(self):   # (#1667) the server down on the morning it began
        self.set_server()
        self.remind(fictorin={})
        self.opt_in("noor", "refills")
        db = self.db()
        self.ntfy.status = 500
        self.assertEqual(self.tick(tries=notify.TRIES), (1, 0))
        self.assertEqual(self.refill(), [("failed", notify.TRIES)])
        db.execute("UPDATE notify_sent SET created=?", (int(self.at("09:01")),))
        self.ntfy.status, self.ntfy.posts = 200, []
        self.assertEqual(self.tick(hm="23:59"), (0, 0), "not again that day")
        self.assertEqual(self.tick(day=1, hm="08:59"), (0, 0), "nor before nine")
        self.assertEqual(self.tick(day=1, hm="09:00"), (1, 1), "the next day, once it's nine, though not yet a whole day on")
        self.assertEqual(self.bodies(), ["Sanguity: a supply is running low for Ines (fictional)"])
        for day in range(1, 8):   # to its end day (D(5)) and past it
            notify._refills_seen.clear()
            self.assertEqual(self.tick(day=day, hm="12:00"), (0, 0), "never again once sent")
        self.assertEqual(self.refill(), [("sent", 1)])

    def test_one_that_keeps_failing_is_tried_a_day_at_a_time_until_its_end(self):   # (#1667)
        self.set_server()
        self.remind(fictorin={})   # its end D(5)
        self.opt_in("noor", "refills")
        self.ntfy.status = 500
        self.assertEqual(self.tick(tries=notify.TRIES), (1, 0))
        self.db().execute("UPDATE notify_sent SET created=?", (int(self.at("09:01")),))
        for day in range(1, 6):
            self.ntfy.posts = []
            for hm in ("09:00", "15:00"):
                notify._refills_seen.clear()   # (a restart)
                self.tick(day=day, hm=hm, tries=notify.TRIES)
            self.assertEqual(len(self.ntfy.posts), notify.TRIES, f"day {day}: one round")
        self.ntfy.status, self.ntfy.posts = 200, []
        self.assertEqual(self.tick(day=6), (0, 0), "its end day passed: no more")
        self.assertEqual((self.refill(), self.ntfy.posts), ([("failed", notify.TRIES)], []))

    def test_running_low_off_and_on_again_before_it_goes(self):   # (#1667)
        self.set_server()
        self.remind(fictorin={})
        self.opt_in("noor", "refills")
        db, noor = self.db(), self.uid["noor"]
        self.assertEqual(notify.due_refills(db, now=self.at("09:01")), 1)
        notify.choose(db, noor, self.pid, "refills", False)
        self.assertEqual(self.tick(hm="09:02"), (0, 0))
        self.assertEqual(self.refill(), [("dropped", 0)])
        self.opt_in("noor", "refills")
        self.assertEqual(self.tick(hm="09:03"), (1, 1), "on again the same day: at the next look")
        for hm in ("09:04", "09:06"):   # off and on again after it went: never twice
            notify.choose(db, noor, self.pid, "refills", False)
            self.assertEqual(self.tick(hm=hm), (0, 0))
            self.opt_in("noor", "refills")
            notify._refills_seen.clear()
            self.assertEqual(self.tick(hm=hm), (0, 0))
        self.assertEqual((self.refill(), len(self.ntfy.posts)), ([("sent", 1)], 1))

    def test_the_server_cleared_and_set_again_before_it_goes(self):   # (#1667)
        self.set_server()
        self.remind(fictorin={})
        self.opt_in("noor", "refills")
        db = self.db()
        self.assertEqual(notify.due_refills(db, now=self.at("09:01")), 1)
        settings.clear(db, ["notify.url"], "install")
        self.assertEqual(self.tick(hm="09:02"), (0, 0))
        self.assertEqual(self.refill(), [("dropped", 0)])
        self.set_server()
        self.assertEqual(self.tick(hm="09:03"), (1, 1), "at the next look")
        settings.clear(db, ["notify.url"], "install")
        self.tick(hm="09:04")
        self.set_server()
        self.assertEqual(self.tick(hm="09:05"), (0, 0), "sent: never again")
        self.assertEqual(self.refill(), [("sent", 1)])

    def test_two_looks_at_once_send_it_once(self):   # (#1667)
        self.set_server()
        self.remind(fictorin={})
        self.opt_in("noor", "refills")
        notify.due_refills(self.db(), now=self.at("09:01"))
        self.db().execute("UPDATE notify_sent SET next_at=0")
        now, real, other = dbm.now(), notify.send, []

        def send(*a, **k):
            """the other look runs whole while this one's request is on its way"""
            if not other:
                other.append(None)
                notify._refills_seen.clear()
                other[0] = (notify.due_refills(self.db(), now=self.at("09:02")), notify.run_queued(self.db(), now=now))
            return real(*a, **k)
        with mock.patch.object(notify, "send", side_effect=send):   # weakened: the real send, a second look run inside the first
            self.assertEqual(notify.run_queued(self.db(), now=now), 1)
        self.assertEqual((other, len(self.ntfy.posts), self.refill()), ([(0, 0)], 1, [("sent", 1)]))

    def test_a_look_that_ends_late_never_unsends_it(self):   # (#1667) sent by another meanwhile: its own failure or drop changes nothing
        self.set_server()
        self.remind(fictorin={})
        self.opt_in("noor", "refills")
        for why in ("failed", "dropped"):
            db = self.db()
            db.execute("DELETE FROM notify_sent"); notify._refills_seen.clear()
            notify.due_refills(db, now=self.at("09:01"))
            db.execute("UPDATE notify_sent SET next_at=0")

            def sent_meanwhile(*_a, **_k):
                self.db().execute("UPDATE notify_sent SET state='sent', tries=1")
                if why == "failed":
                    raise notify.SendError("The notification server answered 500.")
                return False
            # weakened: the other look's send stood in for by its row's end state; what this one writes after is what's tested
            with mock.patch.object(notify, "send" if why == "failed" else "_still_wanted", side_effect=sent_meanwhile):
                self.assertEqual(notify.run_queued(db, now=dbm.now()), 0)
            self.assertEqual(self.refill(), [("sent", 1)], why)

    def test_a_name_that_cant_be_looked_up_says_the_generic_words(self):   # (#1670) and holds back no one else's
        self.set_server()
        self.remind(fictorin={})
        for n in ("noor", "ravi"):
            self.opt_in(n, "refills")
        self.opt_in("noor", "refills_named")   # noor's row first
        db = self.db()
        notify.due_refills(db, now=self.at("09:01"))
        db.execute("UPDATE notify_sent SET next_at=0")
        # weakened: stands in for a profile whose records can't be read; the sends around it are what's tested
        with mock.patch.object(med_reminders, "current", side_effect=RuntimeError("Fictorin")), self.assertLogs("sanguity.notify", "ERROR") as logs:
            self.assertEqual(notify.run_queued(db), 2)
        words = ["Sanguity: a supply is running low for Ines (fictional)"]
        self.assertEqual((self.posts_to("noor"), self.posts_to("ravi")), (words, words))
        self.assertEqual(logs.output, ["ERROR:sanguity.notify:a running-low notification's medication: RuntimeError"])

    def test_its_day_and_nine_in_the_profiles_zone(self):
        self.set_server()
        db = self.db()
        settings.put(db, "dates.timeZone", "Asia/Tokyo", uid=self.uid["noor"])
        self.addCleanup(lambda: settings.clear(dbm.connect(), ["dates.timeZone"], "user", uid=self.uid["noor"]))
        self.remind(fictorin={})
        self.opt_in("noor", "refills")
        self.assertEqual(notify.due_refills(db, now=self.at("08:59", tz="Asia/Tokyo")), 0, "before nine, Tokyo's")
        self.assertEqual(notify.due_refills(db, now=self.at("09:01", tz="Asia/Tokyo")), 1)

    def test_one_profiles_trouble_stops_nothing_else(self):   # Ruling 7
        self.set_server()
        self.remind(fictorin={})
        self.opt_in("noor", "refills")
        db = self.db()
        with mock.patch.object(supply, "remind_due", side_effect=RuntimeError("Fictorin")), self.assertLogs("sanguity.notify", "ERROR") as logs:   # weakened: stands in for a profile whose count fails; the loop around it is what's tested
            self.assertEqual(notify.due_refills(db, now=self.at("09:01")), 0)
        self.assertEqual(logs.output, ["ERROR:sanguity.notify:running low for a profile: RuntimeError"])

    def test_zz_only_the_allowed_words_ever_reach_a_payload(self):   # this class's: generic, or noor's one named
        allowed = {notify.message("refills", "Ines (fictional)"), notify.message("test")}
        posts = self.all_posts + self.ntfy.posts
        self.assertGreaterEqual(len(posts), 3)
        for p in posts:
            self.assertIn(p["body"], allowed)
            said = words_of(p)
            self.assertFalse([w for w in REFILL_WORDS if re.search(rf"\b{re.escape(w)}\b", said)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
