#!/usr/bin/env python3
"""Sign in with OIDC (#1109), against the fake identity provider (tests/fakeoidc.py): a linked identity signs in, an
unknown one is refused; a bad signature, alg none or HS256, the wrong aud, azp or iss, an expired token, a time of
issue that isn't now, a replayed state or nonce, another browser's state and a PKCE verifier that isn't the one sent
are refused; MFA by amr or acr counts, else the account's own second factor is asked for; linking and unlinking need
the fresh check; Sign in with OIDC only is refused before the admin's own sign-in works, refuses passwords and
passkeys on their own once on, and server.manage turns it off; the client secret never reaches a page; nothing is
contacted before a provider is set up. Fictional people only; nothing real is contacted.

  python3 tests/test_oidc.py
"""
import io, json, logging, os, sys, tempfile, threading, time, unittest, urllib.parse
from contextlib import redirect_stdout
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-oidc-test-")
ORIGIN = "http://sanguity.test:8730"
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"), PUBLIC_ORIGINS=ORIGIN, CONNECT_ALLOW_HTTP="1")
os.environ.pop("OIDC_CLIENT_SECRET", None)
os.makedirs(os.path.join(TMP, "records"))
os.makedirs(os.path.join(TMP, "keys"))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, atrest, crypto, db as dbm, main, manage, oidc, profiles as prof, settings, twofactor   # noqa: E402
from tests import netguard   # noqa: E402
from tests.fakeoidc import FakeOIDC   # noqa: E402
from tests.softkey import SoftKey   # noqa: E402

H = {"X-Sanguity": "1"}
PW = {"ada": "a fictional admin's long passphrase", "kim": "seventeen quiet orange kites", "lee": "maple tunnel brisk saddle"}
SECRET = "fictional client secret, never shown"
logging.getLogger("sanguity.security").setLevel(logging.ERROR)   # (assertLogs reads what it needs)


def client():
    return TestClient(main.app, base_url="http://testserver")


def q(url):
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))


def code_now(secret):
    return twofactor._code(secret, int(time.time() // twofactor.PERIOD))


def setUpModule():
    netguard.install()


def tearDownModule():
    netguard.uninstall()
    netguard.check()


class OIDC(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dbm.init()
        db = dbm.connect()
        atrest.check_key(db); atrest.load_pepper(db); prof.bootstrap(db)
        from server import settings_import   # (#1158) what the environment sets (PUBLIC_ORIGINS, above), taken in once
        settings_import.take(db, say=lambda *a: None)
        cls.uid = {n: accounts.create(db, n, is_admin=n == "ada", password=pw)[0] for n, pw in PW.items()}
        cls.lee_secret = twofactor.new_secret()
        db.execute("UPDATE users SET totp_secret=? WHERE id=?", (crypto.enc(cls.lee_secret), cls.uid["lee"]))
        db.execute("UPDATE users SET totp_secret=? WHERE id=?", (crypto.enc(twofactor.new_secret()), cls.uid["ada"]))
        db.close()
        cls.idp = FakeOIDC(client_id="sanguity-test", secret=SECRET).start()

    @classmethod
    def tearDownClass(cls):
        cls.idp.stop()

    def setUp(self):
        self.idp.person = {"sub": "kim-subject-1", "preferred_username": "kim (fictional)"}
        self.idp.token, self.idp.sign, self.idp.header, self.idp.discovery, self.idp.issuer_said = {}, "RS256", {}, {}, None
        self.idp.down, self.idp.slow = False, 0
        self.idp.secret = SECRET
        main.sec.throttle._fails.clear()   # (each test from the same address)
        db = dbm.connect()
        db.execute("DELETE FROM oidc_identities")
        db.execute("DELETE FROM meta WHERE k IN ('oidc', 'oidc.secret', 'oidc.secret_env', 'oidc.auth_time', 'require_2fa')")
        db.close()
        oidc._cache.clear()
        oidc.pending.clear()

    # ------------------------------------------------------------ helpers
    def signed_in(self, name):
        c = client()
        r = c.post("/api/login", json={"username": name, "password": PW[name]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        if r.json().get("two_factor"):
            r = c.post("/api/login/code", json={"ticket": r.json()["ticket"], "code": self.code(name)}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
        return c

    def code(self, name):
        db = dbm.connect()
        secret = crypto.dec(db.execute("SELECT totp_secret FROM users WHERE username=?", (name,)).fetchone()[0])
        db.execute("UPDATE users SET totp_last_step=0 WHERE username=?", (name,))   # (a second code in the same 30 s)
        db.close()
        return code_now(secret)

    def set_up(self, **more):
        """The provider set up, as an admin does under Accounts and sign-in → Sign-in provider."""
        ada = self.signed_in("ada")
        r = ada.put("/api/settings/install/oidc", json={"issuer": self.idp.issuer, "client_id": "sanguity-test",
                                                        "secret": SECRET, "label": "Authentik (fictional)", **more}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        return ada

    def link(self, name, sub):
        db = dbm.connect()
        oidc.link(db, self.uid[name], self.idp.issuer, sub)
        db.close()

    def start(self, c=None):
        c = c or client()
        r = c.post("/api/login/oidc/start", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        return c, r.json()["url"]

    def come_back(self, c, url, **body):
        back = q(self.idp.authorize(url))
        return c.post("/api/login/oidc/return", json={"code": back["code"], "state": back["state"], **body}, headers=H)

    def oidc_sign_in(self):
        c, url = self.start()
        return c, self.come_back(c, url)

    def refused(self, why_in, **token):
        main.sec.throttle._fails.clear()   # (many refusals from one address in a row)
        self.idp.token = token
        c, r = self.oidc_sign_in()
        self.assertEqual(r.status_code, 401, r.text)
        self.assertIn(why_in, r.json()["detail"])
        self.assertEqual(c.get("/api/me").status_code, 401, "no session made")
        return r

    # ------------------------------------------------------------ not set up
    def test_nothing_is_offered_or_contacted_before_a_provider_is_set_up(self):
        before = len(self.idp.requests)
        self.assertEqual(client().get("/api/login/oidc").json(), {"label": None, "only": False})
        self.assertEqual(client().post("/api/login/oidc/start", headers=H).status_code, 404)
        self.assertEqual(oidc.hosts(dbm.connect()), [])
        self.assertEqual(len(self.idp.requests), before, "nothing was contacted")

    # ------------------------------------------------------------ signing in
    def test_a_linked_identity_signs_in_as_a_password_does(self):
        self.set_up()
        self.link("kim", "kim-subject-1")
        with self.assertLogs("sanguity.security", "INFO") as seen:
            c, r = self.oidc_sign_in()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["username"], "kim")
        self.assertEqual(c.get("/api/me").json()["user"]["username"], "kim")
        self.assertTrue(any('"event":"login.ok"' in m and '"method":"oidc"' in m for m in seen.output), seen.output)
        url = next(x for x in reversed(self.idp.requests) if x[1] == "/auth")[2]   # what the authorization request asked
        self.assertEqual(url["code_challenge_method"], "S256")
        self.assertEqual(url["redirect_uri"], ORIGIN + "/login.html", "the redirect URI from the public address, exactly")
        self.assertEqual(url["scope"], "openid email profile")
        self.assertTrue(url["nonce"] and url["state"] and url["code_challenge"])
        token = next(x for x in reversed(self.idp.requests) if x[1].endswith("/token"))[2]
        self.assertNotIn("client_secret", token, "client_secret_basic, as the provider says it takes")
        db = dbm.connect()
        contacts = {crypto.dec(r["host"]) for r in db.execute("SELECT host FROM outside_contacts WHERE purpose=?", (oidc.PURPOSE,))}
        self.assertEqual(contacts, {urllib.parse.urlsplit(self.idp.base).netloc}, "recorded in Outside connections")
        self.assertIsNotNone(db.execute("SELECT last_used FROM oidc_identities").fetchone()[0])
        self.assertEqual(db.execute("SELECT idp_mfa FROM sessions ORDER BY id DESC LIMIT 1").fetchone()[0], 0)
        db.close()

    def test_an_identity_linked_to_no_account_is_refused_and_no_account_is_made(self):
        self.set_up()
        self.idp.person = {"sub": "a-stranger"}
        db = dbm.connect()
        n = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        db.close()
        c, r = self.oidc_sign_in()
        self.assertEqual(r.status_code, 401)
        self.assertIn("isn't linked to an account here", r.json()["detail"])
        db = dbm.connect()
        self.assertEqual(db.execute("SELECT COUNT(*) FROM users").fetchone()[0], n)
        db.close()

    def test_a_disabled_account_cant_sign_in(self):
        self.set_up()
        self.link("kim", "kim-subject-1")
        db = dbm.connect()
        db.execute("UPDATE users SET disabled=1 WHERE id=?", (self.uid["kim"],))
        db.close()
        try:
            c, r = self.oidc_sign_in()
            self.assertEqual(r.status_code, 401)
        finally:
            db = dbm.connect()
            db.execute("UPDATE users SET disabled=0 WHERE id=?", (self.uid["kim"],))
            db.close()

    def test_every_bad_token_is_refused(self):
        self.set_up()
        self.link("kim", "kim-subject-1")
        now = int(time.time())
        for sign, why in (("stranger", "signature isn't the provider's"), ("none", "accepts only RS256 and ES256"),
                          ("HS256", "accepts only RS256 and ES256")):
            self.idp.sign = sign
            self.refused(why)
        self.idp.sign = "RS256"
        self.refused("for another client", aud="someone-else")
        self.refused("another client (azp)", aud=["sanguity-test", "someone-else"])
        self.refused("another client (azp)", azp="someone-else")
        self.refused("issued by", iss="https://idp.elsewhere.test")
        self.refused("expired", exp=now - oidc.SKEW - 5)
        self.refused("time of issue", iat=now + oidc.SKEW + 60)
        self.refused("time of issue", iat=now - oidc.IAT_MOST - oidc.SKEW - 60)
        self.refused("isn't valid yet", nbf=now + oidc.SKEW + 60)
        self.refused("nonce", nonce="not-this-sign-ins")
        self.refused("nonce", nonce=None)
        self.refused("names no subject", sub=None)
        self.idp.header = {"kid": "a-key-it-doesnt-have"}
        self.refused("signature isn't the provider's")
        self.idp.header = {"jku": "https://keys.elsewhere.test/jwks"}
        self.refused("names keys")
        self.idp.header = {}
        self.idp.sign = "ES256"   # its P-256 key: accepted
        c, r = self.oidc_sign_in()
        self.assertEqual(r.status_code, 200, r.text)
        self.idp.sign = "RS256"
        self.idp.token = {"aud": ["sanguity-test", "other"], "azp": "sanguity-test"}   # several audiences, azp ours: accepted
        c, r = self.oidc_sign_in()
        self.assertEqual(r.status_code, 200, r.text)

    def test_a_state_is_good_once_in_the_browser_it_was_started_in(self):
        self.set_up()
        self.link("kim", "kim-subject-1")
        c, url = self.start()
        back = q(self.idp.authorize(url))
        body = {"code": back["code"], "state": back["state"]}
        self.assertEqual(c.post("/api/login/oidc/return", json=body, headers=H).status_code, 200)
        again = c.post("/api/login/oidc/return", json=body, headers=H)
        self.assertEqual(again.status_code, 401, "a replayed state")
        self.assertIn("used already", again.json()["detail"])
        # started in one browser, finished in another: refused, and the state is used up for the first too
        a, url = self.start()
        back = q(self.idp.authorize(url))
        other = client()
        r = other.post("/api/login/oidc/return", json={"code": back["code"], "state": back["state"]}, headers=H)
        self.assertEqual(r.status_code, 401)
        self.assertIn("another browser", r.json()["detail"])
        self.assertEqual(a.post("/api/login/oidc/return", json={"code": back["code"], "state": back["state"]}, headers=H).status_code, 401)
        # a state that expired
        c, url = self.start()
        with mock.patch.object(oidc.time, "time", lambda: time.time_ns() / 1e9 + oidc.STATE_TTL + 1):
            r = self.come_back(c, url)
        self.assertEqual(r.status_code, 401)
        # the provider's own refusal: nothing signed in
        c, url = self.start()
        back = q(self.idp.authorize(url))
        r = c.post("/api/login/oidc/return", json={"state": back["state"], "error": "access_denied"}, headers=H)
        self.assertEqual(r.status_code, 401)
        self.assertIn("didn't sign you in", r.json()["detail"])

    def test_a_full_store_drops_the_flooding_addresss_own_never_anothers(self):
        """Starting many from one place (behind a reverse proxy, every visitor's) is never refused (#1109's recheck), and
        once the store is full drops its own oldest, never someone else's sign-in."""
        self.set_up()
        self.link("kim", "kim-subject-1")
        with mock.patch.object(oidc.pending, "MAX", 40):
            oidc.pending.add("someone-elses", {"expires": time.time() + 60, "ip": "203.0.113.9"})
            c, first = self.start()
            for _ in range(oidc.STARTS_MOST + 20):   # past the old per-address refusal, and past MAX
                c, last = self.start(c)
            self.assertEqual(self.come_back(c, first).status_code, 401, "its own oldest went")
            self.assertEqual(self.come_back(c, last).status_code, 200)
            self.assertIsNotNone(oidc.pending.take("someone-elses"), "nobody else's")

    def test_a_replayed_nonce_is_refused(self):
        self.set_up()
        self.link("kim", "kim-subject-1")
        c, url = self.start()
        first = q(url)["nonce"]
        self.assertEqual(self.come_back(c, url).status_code, 200)
        self.refused("nonce", nonce=first)   # an ID token from that sign-in, brought to a new one

    def test_pkce_s256_is_required_and_its_verifier_is_the_one_sent(self):
        self.set_up()
        self.link("kim", "kim-subject-1")
        self.idp.discovery = {"code_challenge_methods_supported": ["plain"]}
        r = client().post("/api/login/oidc/start", headers=H)
        self.assertEqual(r.status_code, 502)
        self.assertIn("PKCE with S256", r.json()["detail"])
        self.idp.discovery = {}
        oidc._cache.clear()
        c, url = self.start()
        entry = next(iter(oidc.pending._p.values()))
        entry["verifier"] = "x" * 64   # not the one the challenge was made from
        r = self.come_back(c, url)
        self.assertEqual(r.status_code, 401)
        self.assertIn("didn't finish the sign-in (invalid_grant)", r.json()["detail"])

    def test_the_discovery_document_must_name_the_issuer_set_up(self):
        self.set_up()
        self.idp.issuer_said = "https://idp.elsewhere.test"
        r = client().post("/api/login/oidc/start", headers=H)
        self.assertEqual(r.status_code, 502)
        self.assertIn("names its issuer as", r.json()["detail"])

    def test_after_log_out_the_next_sign_in_at_the_provider_asks_who_it_is(self):   # #1526
        """Log out here doesn't log out of the provider, so on a shared browser the next Sign in with... would land in
        the last person's account: after a Log out in this browser, its sign-ins at the provider send prompt=login (and,
        #1641, after any session started in it). In another browser, none does. Nothing is kept on the server."""
        from server import routes_oidc
        r = client().post("/api/logout", headers=H)
        self.assertFalse([v for v in r.headers.get_list("set-cookie") if "oidc" in v], "no provider set up: no mark")
        self.set_up()
        self.link("kim", "kim-subject-1")
        c, url = self.start()
        self.assertNotIn("prompt", q(url), "no Log out in this browser: not asked")
        self.assertEqual(self.come_back(c, url).status_code, 200)
        r = c.post("/api/logout", headers=H)
        self.assertEqual(r.status_code, 200)
        mark = [v for v in r.headers.get_list("set-cookie") if "oidc" in v]
        self.assertEqual(len(mark), 1, mark)
        self.assertTrue(mark[0].startswith("sanguity_oidc_out="), mark)
        self.assertIn("path=/api/login/oidc", mark[0].lower(), "over plain HTTP, sent only to the provider's routes")
        self.assertIn("httponly", mark[0].lower())
        self.assertIn("samesite=strict", mark[0].lower())
        c, url = self.start(c)
        self.assertEqual(q(url).get("prompt"), "login", "the next sign-in after Log out asks who it is")
        self.assertNotIn("prompt", q(self.start()[1]), "another browser isn't asked")
        c, url = self.start(c)
        self.assertEqual(q(url).get("prompt"), "login", "a sign-in left at the provider: the next one is asked too")
        self.assertEqual(self.come_back(c, url).status_code, 200)
        self.assertEqual(q(self.start(c)[1]).get("prompt"), "login", "(#1641) the sign-in that came back started a session: marked again")
        with mock.patch.object(main, "_secure", lambda request: True), mock.patch.object(routes_oidc, "_secure", lambda request: True):   # weakened: stands in for an HTTPS request so the HTTPS cookie is set; _secure itself is not what is tested
            r = client().post("/api/logout", headers=H)
            mark = [v for v in r.headers.get_list("set-cookie") if "oidc" in v]
            self.assertEqual(len(mark), 1, mark)
            self.assertTrue(mark[0].startswith("__Host-sanguity_oidc_out="), mark)
            self.assertIn("Path=/;", mark[0])
            self.assertIn("Secure", mark[0])
            self.assertIn("httponly", mark[0].lower())
            self.assertIn("samesite=strict", mark[0].lower())
            c = client()
            c.cookies.set("__Host-sanguity_oidc_out", mark[0].split(";")[0].split("=", 1)[1])
            self.assertEqual(q(self.start(c)[1]).get("prompt"), "login", "over HTTPS, as over plain HTTP")
            c = client()
            c.cookies.set("sanguity_oidc_out", "1", path="/api/login/oidc")
            self.assertNotIn("prompt", q(self.start(c)[1]), "over HTTPS only the __Host- one is read")

    def test_a_session_that_ends_any_way_leaves_its_browser_marked(self):   # #1641
        """A session started while a provider is set up marks its browser for the session's life and SIGNED_OUT_DAYS
        more, so a provider sign-in there after it ends any way (expiry, idle, revoked, Log out) sends prompt=login: on a
        shared browser the provider's own sign-in can't send the next person in as the last one. A browser's first
        sign-in here still uses the provider's single sign-on, and a second step asked leaves the mark as it is. With no
        provider set up, no mark. Nothing is kept on the server."""
        def marks(r):
            return [v for v in r.headers.get_list("set-cookie") if v.startswith("sanguity_oidc_out=")]
        r = client().post("/api/login", json={"username": "kim", "password": PW["kim"]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(marks(r), [], "no provider set up: no mark")
        self.set_up()
        self.link("kim", "kim-subject-1")
        self.link("lee", "lee-subject-1")
        db = dbm.connect()
        schema = db.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
        keys = {r[0] for r in db.execute("SELECT k FROM meta")}
        db.close()
        c, url = self.start()
        self.assertNotIn("prompt", q(url), "a browser's first sign-in here: the provider's single sign-on")
        r = self.come_back(c, url)
        self.assertEqual(r.status_code, 200, r.text)
        life = main._length("SESSION_HOURS_WITHOUT_2FA") * 3600 + oidc.SIGNED_OUT_DAYS * 86400
        self.assertEqual(len(marks(r)), 1, r.headers.get_list("set-cookie"))
        self.assertIn(f"Max-Age={life};", marks(r)[0], "the session's life and SIGNED_OUT_DAYS")
        self.assertIn("path=/api/login/oidc", marks(r)[0].lower())
        self.assertIn("httponly", marks(r)[0].lower())
        self.assertIn("samesite=strict", marks(r)[0].lower())
        db = dbm.connect()
        db.execute("UPDATE sessions SET expires=? WHERE user_id=?", (dbm.now() - 1, self.uid["kim"]))   # it expired
        db.close()
        self.assertEqual(c.get("/api/me").status_code, 401)
        self.assertEqual(q(self.start(c)[1]).get("prompt"), "login", "after an expired session: asked who it is")
        self.assertNotIn("prompt", q(self.start()[1]), "another browser isn't asked")
        # a password sign-in starts a session too; revoked (Sign out everywhere, an admin's): asked as well
        pw = client()
        r = pw.post("/api/login", json={"username": "kim", "password": PW["kim"]}, headers=H)
        self.assertEqual(len(marks(r)), 1, r.headers.get_list("set-cookie"))
        db = dbm.connect()
        db.execute("DELETE FROM sessions WHERE user_id=?", (self.uid["kim"],))
        db.close()
        self.assertEqual(pw.get("/api/me").status_code, 401)
        self.assertEqual(q(self.start(pw)[1]).get("prompt"), "login", "after a revoked session: asked who it is")
        # a second step asked: no session yet, and the mark is left for the next sign-in
        self.idp.person = {"sub": "lee-subject-1"}
        c, url = self.start(c)
        r = self.come_back(c, url)
        self.assertTrue(r.json().get("two_factor"), r.text)
        self.assertEqual(marks(r), [])
        self.assertEqual(q(self.start(c)[1]).get("prompt"), "login", "the second step not done: still asked")
        r = c.post("/api/login/code", json={"ticket": r.json()["ticket"], "code": self.code("lee")}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn(f"Max-Age={main._length('SESSION_DAYS') * 86400 + oidc.SIGNED_OUT_DAYS * 86400};", marks(r)[0],
                      "set again for the session the code started")
        # nothing kept on the server: no table or column added, no install-wide value but when the provider said it
        # signed its person in (oidc.says_when), and the mark's name nowhere in the database
        db = dbm.connect()
        self.assertEqual(db.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall(), schema)
        self.assertLessEqual({r[0] for r in db.execute("SELECT k FROM meta")} - keys, {oidc.AUTH_TIME_META})
        self.assertNotIn("oidc_out", "\n".join(db.iterdump()))
        db.close()

    def test_a_link_or_a_fresh_check_at_the_provider_marks_a_session_from_before_it(self):   # #1641's review
        """A session started before the provider was set up has no mark. Linking an identity there, or the fresh check
        there, signs its person in at the provider in that browser, so it marks the browser too, for what's left of the
        session and SIGNED_OUT_DAYS more: once that session ends, the next sign-in there is asked who it is."""
        def mark_age(r):
            got = [v for v in r.headers.get_list("set-cookie") if v.startswith("sanguity_oidc_out=")]
            self.assertEqual(len(got), 1, r.headers.get_list("set-cookie"))
            self.assertIn("path=/api/login/oidc", got[0].lower())
            return int(got[0].split("Max-Age=")[1].split(";")[0])

        def ended_then_asked(c, name):
            db = dbm.connect()
            db.execute("UPDATE sessions SET expires=? WHERE user_id=?", (dbm.now() - 1, self.uid[name]))
            db.close()
            self.assertEqual(c.get("/api/me").status_code, 401)
            self.assertEqual(q(self.start(c)[1]).get("prompt"), "login", f"{name}: asked who it is after the session ended")
        kim, lee = self.signed_in("kim"), self.signed_in("lee")   # no provider yet: no mark
        self.set_up()
        days = oidc.SIGNED_OUT_DAYS * 86400
        r = kim.post("/api/me/oidc/start", json={"password": PW["kim"]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        r = self.come_back(kim, r.json()["url"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(days < mark_age(r) <= days + main._length("SESSION_HOURS_WITHOUT_2FA") * 3600, "the link's")
        ended_then_asked(kim, "kim")
        self.link("lee", "lee-subject-1")
        self.idp.person = {"sub": "lee-subject-1"}
        r = lee.post("/api/me/reauth/oidc/start", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        r = self.come_back(lee, r.json()["url"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["reauth"])
        self.assertTrue(days < mark_age(r) <= days + main._length("SESSION_DAYS") * 86400, "the fresh check's")
        ended_then_asked(lee, "lee")

    def test_a_failed_discovery_is_remembered_for_a_while(self):   # #1551
        """While the provider is down, starts within FAILED_SECONDS answer 502 from the first failure: one outbound
        attempt and one Outside connections row per window, not one per start. Test connection still asks."""
        ada = self.set_up()
        self.idp.down = True
        db = dbm.connect()

        def tries():
            return sum(1 for x in self.idp.requests if x[1].endswith("/.well-known/openid-configuration"))

        def rows():
            return db.execute("SELECT COUNT(*) FROM activity WHERE action='outside'").fetchone()[0]
        before = (tries(), rows())
        said = set()
        for _ in range(5):
            r = client().post("/api/login/oidc/start", headers=H)
            self.assertEqual(r.status_code, 502, r.text)
            said.add(r.json()["detail"])
        self.assertEqual((tries(), rows()), (before[0] + 1, before[1] + 1), "one attempt and one row for five starts")
        self.assertEqual(len(said), 1, said)
        self.assertIn("discovery document", said.pop())
        r = ada.post("/api/settings/install/oidc/test", headers=H)   # an admin's Test connection asks again
        self.assertEqual(r.status_code, 502, r.text)
        self.assertEqual(tries(), before[0] + 2)
        for issuer, (at, e) in list(oidc._cache.failed.items()):   # the window over
            oidc._cache.failed[issuer] = (at - oidc.FAILED_SECONDS - 1, e)
        for _ in range(3):
            self.assertEqual(client().post("/api/login/oidc/start", headers=H).status_code, 502)
        self.assertEqual((tries(), rows()), (before[0] + 3, before[1] + 3),
                         "asked again once the window is over: one attempt and one row in the next window too")
        self.idp.down = False
        for issuer, (at, e) in list(oidc._cache.failed.items()):
            oidc._cache.failed[issuer] = (at - oidc.FAILED_SECONDS - 1, e)
        self.assertEqual(client().post("/api/login/oidc/start", headers=H).status_code, 200, "back up: signs in again")
        db.close()

    def test_starts_while_a_discovery_is_asked_wait_for_it(self):   # #1551's review
        """Starts arriving while the first one's discovery is still waiting on a hanging provider wait for its answer
        (at most OIDC_TIMEOUT) and say the same 502: one attempt and one Outside connections row in all."""
        self.set_up()
        self.idp.down, self.idp.slow = True, 0.5
        db = dbm.connect()
        tries = lambda: sum(1 for x in self.idp.requests if x[1].endswith("/.well-known/openid-configuration"))  # noqa: E731
        rows = lambda: db.execute("SELECT COUNT(*) FROM activity WHERE action='outside'").fetchone()[0]  # noqa: E731
        before, got = (tries(), rows()), []

        def go():
            got.append(client().post("/api/login/oidc/start", headers=H).status_code)
        threads = [threading.Thread(target=go) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        self.assertEqual(got, [502] * 5)
        self.assertEqual((tries(), rows()), (before[0] + 1, before[1] + 1), "one attempt and one row for five at once")
        db.close()

    # ------------------------------------------------------------ two factors
    def test_the_providers_two_factors_count_otherwise_the_accounts_own_is_asked_for(self):
        self.set_up(acr="gold")
        self.link("lee", "lee-subject-1")
        self.idp.person = {"sub": "lee-subject-1"}
        self.idp.token = {"amr": ["pwd"]}
        c, r = self.oidc_sign_in()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["two_factor"], "one factor at the provider: the account's code next")
        self.assertEqual(c.get("/api/me").status_code, 401)
        with self.assertLogs("sanguity.security", "INFO") as seen:
            r = c.post("/api/login/code", json={"ticket": r.json()["ticket"], "code": self.code("lee")}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(any('"method":"oidc + code"' in m for m in seen.output), seen.output)
        for token in ({"amr": ["pwd", "mfa"]}, {"amr": ["pwd", "hwk"]}, {"amr": ["otp", "fpt"]}, {"acr": "gold"}):
            self.idp.token = token
            c, r = self.oidc_sign_in()
            self.assertEqual(r.status_code, 200, r.text)
            self.assertNotIn("two_factor", r.json(), token)
            self.assertEqual(c.get("/api/me").json()["user"]["username"], "lee")
        self.idp.token = {"acr": "silver"}
        c, r = self.oidc_sign_in()
        self.assertTrue(r.json()["two_factor"], "an acr that isn't the one set")
        for token in ({"amr": ["otp"]}, {"amr": ["hwk"]}, {"amr": ["otp", "otp"]}, {"amr": ["pwd", "made-up"]}):   # one method: one factor
            self.idp.token = token
            c, r = self.oidc_sign_in()
            self.assertTrue(r.json().get("two_factor"), token)

    def test_where_two_factor_is_required_the_providers_counts_for_its_session(self):
        self.set_up()
        self.link("kim", "kim-subject-1")
        db = dbm.connect()
        dbm.meta_set(db, "require_2fa", "1")
        db.close()
        c, r = self.oidc_sign_in()
        self.assertEqual(r.status_code, 200)
        self.assertTrue(c.get("/api/me").json()["user"]["needs_two_factor"], "one factor: kim sets up her own, as now")
        self.assertEqual(c.get("/api/lab-names").status_code, 403)
        self.idp.token = {"amr": ["mfa"]}
        c, r = self.oidc_sign_in()
        me = c.get("/api/me").json()["user"]
        self.assertFalse(me["needs_two_factor"])
        self.assertFalse(me["two_factor"], "the account itself still has none")
        self.assertEqual(c.get("/api/lab-names").status_code, 200)

    # ------------------------------------------------------------ linking
    def test_linking_needs_the_password_and_unlinking_works(self):
        """Linking asks the password, as adding a passkey does (#1109's review): a sign-in's own fresh check isn't enough."""
        self.set_up()
        kim = self.signed_in("kim")   # (fresh: just signed in)
        for body in ({}, {"password": "not kim's password at all"}):
            r = kim.post("/api/me/oidc/start", json=body, headers=H)
            self.assertEqual(r.status_code, 403, body)
            self.assertEqual(r.json()["detail"], "Your password is wrong.")
        r = kim.post("/api/me/oidc/start", json={"password": PW["kim"]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(q(r.json()["url"])["prompt"], "login")
        back = q(self.idp.authorize(r.json()["url"]))
        r = kim.post("/api/login/oidc/return", json={"code": back["code"], "state": back["state"]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["name"], "kim (fictional)")
        mine = kim.get("/api/me/oidc").json()
        self.assertEqual([i["name"] for i in mine["identities"]], ["kim (fictional)"])
        self.assertEqual(mine["provider"]["label"], "Authentik (fictional)")
        c, r = self.oidc_sign_in()
        self.assertEqual(r.json()["username"], "kim")
        # the same identity can't be linked to another account
        lee = self.signed_in("lee")
        r = lee.post("/api/me/oidc/start", json={"password": PW["lee"]}, headers=H)
        back = q(self.idp.authorize(r.json()["url"]))
        r = lee.post("/api/login/oidc/return", json={"code": back["code"], "state": back["state"]}, headers=H)
        self.assertEqual(r.status_code, 409)
        self.assertIn("another account", r.json()["detail"])
        # unlinking: the fresh check, then it no longer signs in; the other sign-in (c) ends
        iid = mine["identities"][0]["id"]
        db = dbm.connect()
        db.execute("UPDATE sessions SET verified_at=0 WHERE user_id=?", (self.uid["kim"],))
        db.close()
        self.assertEqual(kim.request("DELETE", f"/api/me/oidc/{iid}", headers=H).json()["detail"], "reauth_required")
        kim.post("/api/me/reauth", json={"secret": PW["kim"]}, headers=H)
        r = kim.request("DELETE", f"/api/me/oidc/{iid}", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(c.get("/api/me").status_code, 401, "every other sign-in ends")
        self.assertEqual(kim.get("/api/me/oidc").json()["identities"], [])
        c, r = self.oidc_sign_in()
        self.assertEqual(r.status_code, 401)

    def test_an_oidc_sign_in_as_its_identity_is_unlinked_starts_no_session(self):   # #1727's review
        """A sign-in at the provider whose identity is unlinked (by its person, from another session) after it was
        looked up, is refused as an identity not linked here is; with the account's own second step, after that step's
        ticket was taken, as a ticket gone stale is. It starts no session that the unlink's sign-out never ended."""
        self.set_up()
        for name, second_step in (("kim", False), ("lee", True)):
            self.link(name, f"{name}-subject-1")
            self.idp.person = {"sub": f"{name}-subject-1", "preferred_username": f"{name} (fictional)"}
            me = self.signed_in(name)   # (fresh: just signed in)
            iid = me.get("/api/me/oidc").json()["identities"][0]["id"]
            where = (main._tickets, "consume") if second_step else (oidc, "account_for")
            real, done = getattr(*where), []

            def meanwhile(*a, **k):
                out = real(*a, **k)
                if out and not done:   # its person unlinks it meanwhile
                    done.append(me.request("DELETE", f"/api/me/oidc/{iid}", headers=H))
                return out
            with mock.patch.object(*where, meanwhile):   # weakened: the unlink lands between the identity's lookup (or the ticket's taking) and the session's start; that start's check is what is tested
                c, r = self.oidc_sign_in()
                if second_step:
                    r = c.post("/api/login/code", json={"ticket": r.json()["ticket"], "code": self.code(name)}, headers=H)
            self.assertEqual(done[0].status_code, 200, done[0].text)
            self.assertEqual(r.status_code, 401, (name, r.text))
            self.assertIn("That took too long" if second_step else "isn't linked to an account here", r.json()["detail"])
            self.assertEqual(c.get("/api/me").status_code, 401, name)
            self.assertEqual(me.get("/api/me").status_code, 200, name)

    def test_a_link_from_a_session_ended_mid_return_is_refused(self):   # #1750
        """A link whose session is ended (Sign out all other devices, from its person's other session) right after the
        return found it still signed in is refused as from a session that has ended: no identity is linked."""
        from server import routes_oidc
        self.set_up()
        kim, kim_too = self.signed_in("kim"), self.signed_in("kim")
        r = kim.post("/api/me/oidc/start", json={"password": PW["kim"]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        back = q(self.idp.authorize(r.json()["url"]))
        real, done = routes_oidc._here, []

        def meanwhile(*a, **k):
            s = real(*a, **k)
            if not done:   # its person signs out every other device meanwhile
                done.append(kim_too.post("/api/sessions/revoke-others", headers=H))
            return s
        with mock.patch.object(routes_oidc, "_here", meanwhile):   # weakened: stands in for the return's session check so the sign-out lands right after it; the link's own check is what is tested
            r = kim.post("/api/login/oidc/return", json={"code": back["code"], "state": back["state"]}, headers=H)
        self.assertEqual(done[0].status_code, 200, done[0].text)
        self.assertEqual(r.status_code, 401, r.text)
        db = dbm.connect()
        self.assertEqual(db.execute("SELECT COUNT(*) FROM oidc_identities WHERE user_id=?", (self.uid["kim"],)).fetchone()[0], 0)
        db.close()
        self.assertEqual(kim_too.get("/api/me").status_code, 200)

    def test_an_unlink_from_a_session_ended_mid_request_is_refused(self):   # #1750's review
        """An unlink whose session is ended (Sign out all other devices, from its person's other session) after its
        checks is refused as from a session that has ended: the identity stays linked, and the other session isn't
        signed out by it."""
        from server import routes_oidc
        self.set_up()
        self.link("kim", "kim-subject-1")
        kim, kim_too = self.signed_in("kim"), self.signed_in("kim")   # (fresh: just signed in)
        iid = kim.get("/api/me/oidc").json()["identities"][0]["id"]
        real, done = routes_oidc._last_way_in, []

        def meanwhile(*a, **k):
            out = real(*a, **k)
            if not done:   # its person signs out every other device meanwhile
                done.append(kim_too.post("/api/sessions/revoke-others", headers=H))
            return out
        with mock.patch.object(routes_oidc, "_last_way_in", meanwhile):   # weakened: stands in for the unlink's last check so the sign-out lands right after it; the unlink's own check is what is tested
            r = kim.request("DELETE", f"/api/me/oidc/{iid}", headers=H)
        self.assertEqual(done[0].status_code, 200, done[0].text)
        self.assertEqual(r.status_code, 401, r.text)
        self.assertEqual([i["id"] for i in kim_too.get("/api/me/oidc").json()["identities"]], [iid])
        self.assertEqual(kim_too.get("/api/me").status_code, 200)

    def test_a_link_finishes_only_for_the_sign_in_that_started_it(self):
        self.set_up()
        kim = self.signed_in("kim")
        r = kim.post("/api/me/oidc/start", json={"password": PW["kim"]}, headers=H)
        back = q(self.idp.authorize(r.json()["url"]))
        kim.post("/api/logout", headers=H)
        r = kim.post("/api/login/oidc/return", json={"code": back["code"], "state": back["state"]}, headers=H)
        self.assertEqual(r.status_code, 401)
        self.assertIn("signed out", r.json()["detail"])

    def test_an_admin_links_and_unlinks_an_accounts_identity_after_the_fresh_check(self):
        ada = self.set_up()
        db = dbm.connect()
        db.execute("UPDATE sessions SET verified_at=0 WHERE user_id=?", (self.uid["ada"],))
        db.close()
        r = ada.post(f"/api/users/{self.uid['kim']}/oidc", json={"subject": "kim-subject-1"}, headers=H)
        self.assertEqual(r.json()["detail"], "reauth_required")
        ada.post("/api/me/reauth", json={"secret": PW["ada"]}, headers=H)
        self.assertEqual(ada.post(f"/api/users/{self.uid['kim']}/oidc", json={"subject": "has space"}, headers=H).status_code, 400)
        r = ada.post(f"/api/users/{self.uid['kim']}/oidc", json={"subject": "kim-subject-1"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        listed = {u["username"]: u["oidc"] for u in ada.get("/api/users").json()}
        self.assertEqual([i["subject"] for i in listed["kim"]], ["kim-subject-1"])
        c, r = self.oidc_sign_in()
        self.assertEqual(r.json()["username"], "kim")
        r = ada.request("DELETE", f"/api/users/{self.uid['kim']}/oidc/{listed['kim'][0]['id']}", headers=H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(c.get("/api/me").status_code, 401, "the account is signed out everywhere")

    def test_an_admin_sees_and_unlinks_an_identity_linked_at_an_earlier_provider(self):   # #1588
        """An account's identities at an earlier issuer are listed for an admin, marked not current, and unlinked by the
        same route, with a provider set up now or none at all: none is left to sign in again were that one set back."""
        ada = self.set_up()
        db = dbm.connect()
        old = oidc.link(db, self.uid["kim"], "https://old-idp.example/realms/home", "kim-old-subject")
        oidc.link(db, self.uid["kim"], self.idp.issuer, "kim-subject-1")
        db.close()
        listed = {u["username"]: u["oidc"] for u in ada.get("/api/users").json()}
        self.assertEqual([(i["subject"], i["current"]) for i in listed["kim"]], [("kim-old-subject", False), ("kim-subject-1", True)])
        r = ada.request("DELETE", f"/api/users/{self.uid['kim']}/oidc/{old}", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        db = dbm.connect()
        again = oidc.link(db, self.uid["kim"], "https://old-idp.example/realms/home", "kim-old-subject")
        oidc.save(db, {**oidc.load(db), "issuer": "", "only": False})   # no provider now
        db.close()
        listed = {u["username"]: u["oidc"] for u in ada.get("/api/users").json()}
        self.assertEqual({i["subject"] for i in listed["kim"]}, {"kim-old-subject", "kim-subject-1"})
        self.assertFalse(any(i["current"] for i in listed["kim"]))
        r = ada.request("DELETE", f"/api/users/{self.uid['kim']}/oidc/{again}", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        db = dbm.connect()
        self.assertEqual([r[0] for r in db.execute("SELECT subject FROM oidc_identities WHERE user_id=?", (self.uid["kim"],))],
                         ["kim-subject-1"])
        db.close()

    def test_one_sees_and_unlinks_ones_own_identity_linked_at_an_earlier_provider(self):   # #1642
        """Settings → You lists every identity of one's own, an earlier issuer's marked not current, and unlinks it by
        the same route, with a provider set up now (OIDC only on, the current one left: not the last way in) or none."""
        ada = self.set_up()
        db = dbm.connect()
        old = oidc.link(db, self.uid["ada"], "https://old-idp.example/realms/home", "ada-old-subject")
        oidc.link(db, self.uid["ada"], self.idp.issuer, "ada-subject-1")
        oidc.used(db, self.idp.issuer, "ada-subject-1")
        oidc.save(db, {**oidc.load(db), "only": True})
        db.close()
        mine = ada.get("/api/me/oidc").json()
        self.assertEqual([(i["subject"], i["current"]) for i in mine["identities"]],
                         [("ada-old-subject", False), ("ada-subject-1", True)])
        r = ada.request("DELETE", f"/api/me/oidc/{old}", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([i["subject"] for i in ada.get("/api/me/oidc").json()["identities"]], ["ada-subject-1"])
        db = dbm.connect()
        again = oidc.link(db, self.uid["ada"], "https://old-idp.example/realms/home", "ada-old-subject")
        oidc.save(db, {**oidc.load(db), "issuer": "", "only": False})   # no provider now
        db.close()
        mine = ada.get("/api/me/oidc")
        self.assertEqual(mine.status_code, 200, mine.text)
        self.assertIsNone(mine.json()["provider"])
        self.assertEqual({(i["subject"], i["current"]) for i in mine.json()["identities"]},
                         {("ada-old-subject", False), ("ada-subject-1", False)})
        r = ada.request("DELETE", f"/api/me/oidc/{again}", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([i["subject"] for i in ada.get("/api/me/oidc").json()["identities"]], ["ada-subject-1"])

    def test_a_sign_in_is_fresh_only_when_the_provider_signed_its_person_in_just_now(self):   # #1187
        """The session a provider's sign-in starts passes the fresh check only as long as its ID token's auth_time says
        (the person signed in at the provider within REAUTH_MINUTES): a provider that sent the browser straight back
        on a session from a day before, or said nothing of when, starts one that asks again."""
        self.set_up()
        self.link("ada", "ada-subject-1")
        self.idp.person = {"sub": "ada-subject-1"}
        verified = lambda: dbm.connect().execute("SELECT verified_at FROM sessions ORDER BY id DESC LIMIT 1").fetchone()[0]  # noqa: E731
        link_kim = lambda c: c.post(f"/api/users/{self.uid['kim']}/oidc", json={"subject": "kim-subject-9"}, headers=H)  # noqa: E731
        for token in ({"amr": ["pwd", "mfa"], "auth_time": int(time.time()) - 86400}, {"amr": ["pwd", "mfa"], "auth_time": None}):
            self.idp.token = token
            c, r = self.oidc_sign_in()
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(c.get("/api/me").json()["user"]["username"], "ada")
            self.assertEqual(link_kim(c).json()["detail"], "reauth_required", token)
        self.assertLessEqual(verified() or 0, int(time.time()) - 86400)
        then = int(time.time()) - 120   # two minutes before: fresh, until two minutes before REAUTH_MINUTES are up
        self.idp.token = {"amr": ["pwd", "mfa"], "auth_time": then}
        c, r = self.oidc_sign_in()
        self.assertEqual(verified(), then, "when the provider says, not when it came back")
        self.assertEqual(link_kim(c).status_code, 200)
        self.idp.token = {"amr": ["pwd", "mfa"], "auth_time": int(time.time()) + 3600}   # (a clock ahead: never later than now)
        c, r = self.oidc_sign_in()
        self.assertLessEqual(verified(), int(time.time()))
        # (#1187's review) one factor said, so the account's second step: a passkey's tap alone keeps the provider's
        # day-old time (a person at the browser can ask for the assertion without the key's PIN); a PIN or a
        # fingerprint, or a typed code, is a fresh check of its own
        unlink_kim = lambda: dbm.connect().execute("DELETE FROM oidc_identities WHERE user_id=?", (self.uid["kim"],))  # noqa: E731
        here = {**H, "Origin": "http://localhost"}   # (passkeys need HTTPS, or this computer's own name)
        ada = TestClient(main.app, base_url="http://localhost")
        r = ada.post("/api/login", json={"username": "ada", "password": PW["ada"]}, headers=H)
        self.assertEqual(ada.post("/api/login/code", json={"ticket": r.json()["ticket"], "code": self.code("ada")}, headers=H).status_code, 200)
        key = SoftKey(origin="http://localhost")
        o = ada.post("/api/me/passkeys/options", json={"password": PW["ada"]}, headers=here).json()
        self.assertEqual(ada.post("/api/me/passkeys", json={"state": o["state"], "credential": key.create(o["options"]), "name": "Key"},
                                  headers=here).status_code, 200)
        try:
            self.idp.token = {"auth_time": int(time.time()) - 86400}
            for user_verified, fresh in ((False, False), (True, True)):
                c, url = self.start(TestClient(main.app, base_url="http://localhost"))
                t = self.come_back(c, url).json()["ticket"]
                o = c.post("/api/login/passkey/options", json={"ticket": t}, headers=here).json()
                r = c.post("/api/login/passkey", json={"state": o["state"], "credential": key.get(o["options"], verified=user_verified),
                                                       "ticket": t}, headers=here)
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(c.get("/api/me").json()["user"]["username"], "ada")
                unlink_kim()
                self.assertEqual(link_kim(c).status_code == 200, fresh, user_verified)
            c, url = self.start(TestClient(main.app, base_url="http://localhost"))
            t = self.come_back(c, url).json()["ticket"]
            self.assertEqual(c.post("/api/login/code", json={"ticket": t, "code": self.code("ada")}, headers=H).status_code, 200)
            unlink_kim()
            self.assertEqual(link_kim(c).status_code, 200, "a typed code: fresh")
        finally:
            dbm.connect().execute("DELETE FROM passkeys WHERE user_id=?", (self.uid["ada"],))

    def test_made_up_returns_dont_count_and_a_known_browser_counts_on_its_own(self):   # #1187
        """Everyone behind one reverse proxy has its address: a return whose state matches nothing isn't counted (it
        never reached the provider, and a state can't be guessed), and a browser that has signed in here before counts
        its own failures, so a stranger's 20 real starts with a bad code hold up only browsers not known here."""
        self.set_up()
        self.link("kim", "kim-subject-1")
        kim, r = self.oidc_sign_in()   # kim's browser has signed in once: it's known (sg_device)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(any(ck.name == "sg_device" for ck in kim.cookies.jar))
        main.sec.throttle._fails.clear()
        failures = lambda: dbm.connect().execute("SELECT COUNT(*) FROM signin_failures").fetchone()[0]  # noqa: E731
        kept = failures()
        stranger = client()
        for i in range(25):
            r = stranger.post("/api/login/oidc/return", json={"state": f"made-up-{i}", "code": "x"}, headers=H)
            self.assertEqual(r.status_code, 401, r.text)
        self.assertEqual(failures(), kept, "nor kept as failed sign-ins: anyone could add them without limit")
        backs = [q(self.idp.authorize(self.start(stranger)[1])) for _ in range(8)]   # real states, from another browser
        before = len(self.idp.requests)
        for back in backs:   # sent through kim's browser (a page elsewhere opening login.html?state=…&code=x)
            r = kim.post("/api/login/oidc/return", json={"code": "x", "state": back["state"]}, headers=H)
            self.assertIn("another browser", r.json()["detail"])
        self.assertEqual(len(self.idp.requests), before, "the provider isn't asked")
        self.assertEqual(failures(), kept)
        c, url = self.start(kim)
        self.assertEqual(self.come_back(c, url).status_code, 200, "nor counted: nothing in them reached the provider")
        self.assertEqual(self.oidc_sign_in()[1].status_code, 200, "made-up states aren't counted: a new browser still gets in")
        before = len(self.idp.requests)
        for _ in range(20):   # real starts, back with a code the provider never gave
            c, url = self.start(client())
            back = q(self.idp.authorize(url))
            self.assertEqual(c.post("/api/login/oidc/return", json={"code": "made-up", "state": back["state"]}, headers=H).status_code, 401)
        self.assertGreater(len(self.idp.requests), before)
        self.assertEqual(self.oidc_sign_in()[1].status_code, 429, "a browser not known here: held up with its address")
        c, url = self.start(kim)
        self.assertEqual(self.come_back(c, url).status_code, 200, "kim's own browser: counted on its own")
        for _ in range(5):   # and its own failures still wait
            c, url = self.start(kim)
            back = q(self.idp.authorize(url))
            self.assertEqual(kim.post("/api/login/oidc/return", json={"code": "made-up", "state": back["state"]}, headers=H).status_code, 401)
        c, url = self.start(kim)
        self.assertEqual(self.come_back(c, url).status_code, 429)

    # ------------------------------------------------------------ the provider's settings
    def test_the_client_secret_is_encrypted_and_never_given_to_a_page(self):
        ada = self.set_up()
        got = ada.get("/api/settings/install/oidc")
        self.assertEqual(got.json()["secret"], "install")
        self.assertEqual(got.json()["redirect_uri"], ORIGIN + "/login.html")
        for path in ("/api/settings/install/oidc", "/api/settings/install", "/api/users", "/api/activity", "/api/me", "/api/login/oidc"):
            self.assertNotIn(SECRET, ada.get(path).text, path)
        db = dbm.connect()
        stored = dbm.meta_get(db, oidc.SECRET_META)
        self.assertTrue(stored.startswith(crypto.FIELD) and SECRET not in stored)
        self.assertNotIn(SECRET, dbm.meta_get(db, oidc.OIDC_META))
        db.close()
        # the environment's wins, and then it can't be changed here
        with mock.patch.dict(os.environ, {"OIDC_CLIENT_SECRET": "the environment's (fictional)"}):
            self.assertEqual(ada.get("/api/settings/install/oidc").json()["secret"], "environment")
            self.assertEqual(ada.put("/api/settings/install/oidc", json={"secret": "another"}, headers=H).status_code, 409)
            self.idp.secret = "the environment's (fictional)"
            self.link("kim", "kim-subject-1")
            c, r = self.oidc_sign_in()
            self.assertEqual(r.status_code, 200, r.text)

    def test_the_client_secret_goes_to_its_issuers_origin_alone(self):   # #1553
        """A client secret saved here is dropped when the issuer moves to another scheme and host (another path on the
        same one keeps it): set back, it's still gone, to be typed again. The environment's (OIDC_CLIENT_SECRET) is kept
        for the issuer it was first sent to: an issuer elsewhere gets none, said on the page, until the environment's
        secret is changed, when the next issuer it goes to is the one it's kept for."""
        other = FakeOIDC(client_id="sanguity-test").start()   # a public client there: a secret sent would be refused
        try:
            ada = self.set_up()
            r = ada.put("/api/settings/install/oidc", json={"issuer": self.idp.issuer + "/another"}, headers=H)
            self.assertEqual(r.json()["secret"], "install", "the same scheme and host: kept")
            u = urllib.parse.urlsplit(self.idp.issuer)
            for moved in (f"http://{u.hostname}:1{u.path}", f"https://{u.netloc}{u.path}"):   # another port; another scheme
                ada.put("/api/settings/install/oidc", json={"issuer": self.idp.issuer, "secret": SECRET}, headers=H)
                r = ada.put("/api/settings/install/oidc", json={"issuer": moved}, headers=H)
                self.assertEqual(r.status_code, 200, r.text)
                self.assertIsNone(r.json()["secret"], f"the same host, another origin: dropped ({moved})")
            ada.put("/api/settings/install/oidc", json={"issuer": self.idp.issuer, "secret": SECRET}, headers=H)
            r = ada.put("/api/settings/install/oidc", json={"issuer": other.issuer}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertIsNone(r.json()["secret"], "another host: dropped")
            db = dbm.connect()
            self.assertIsNone(dbm.meta_get(db, oidc.SECRET_META))
            self.assertEqual(oidc.client_secret(db), "")
            db.close()
            self.assertIsNone(ada.put("/api/settings/install/oidc", json={"issuer": self.idp.issuer}, headers=H).json()["secret"],
                              "set back: still gone, typed again")
            with mock.patch.dict(os.environ, {"OIDC_CLIENT_SECRET": SECRET}):
                self.link("kim", "kim-subject-1")
                c, r = self.oidc_sign_in()
                self.assertEqual(r.status_code, 200, r.text)
                self.assertFalse(ada.get("/api/settings/install/oidc").json()["secret_elsewhere"])
                r = ada.put("/api/settings/install/oidc", json={"issuer": other.issuer}, headers=H)
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual((r.json()["secret"], r.json()["secret_elsewhere"]), ("environment", True))
                db = dbm.connect()
                oidc.link(db, self.uid["kim"], other.issuer, "kim-subject-1")
                self.assertEqual(oidc.client_secret(db), "", "not for this issuer")
                db.close()
                c, url = self.start()
                back = q(other.authorize(url))
                r = c.post("/api/login/oidc/return", json={"code": back["code"], "state": back["state"]}, headers=H)
                self.assertEqual(r.status_code, 200, "no secret sent: a public client's sign-in, which the provider took")
                token = next(x for x in reversed(other.requests) if x[1].endswith("/token"))[2]
                self.assertNotIn("client_secret", token)
                self.assertNotIn(SECRET, json.dumps(other.requests))
                # set back: its own issuer again, the secret sent there
                r = ada.put("/api/settings/install/oidc", json={"issuer": self.idp.issuer}, headers=H)
                self.assertFalse(r.json()["secret_elsewhere"])
                c, r = self.oidc_sign_in()
                self.assertEqual(r.status_code, 200, "the secret sent to its own issuer again, which takes it")
                ada.put("/api/settings/install/oidc", json={"issuer": other.issuer}, headers=H)
            # the binding follows the issuer, not the value (the lead's ruling): a changed secret isn't sent to the
            # issuer an admin set either, until the server's command line binds it again to the one set up then
            with mock.patch.dict(os.environ, {"OIDC_CLIENT_SECRET": "a new one (fictional)"}):
                db = dbm.connect()
                self.assertEqual(oidc.client_secret(db), "", "a new secret: still bound to the first issuer")
                self.assertTrue(ada.get("/api/settings/install/oidc").json()["secret_elsewhere"])
                with redirect_stdout(io.StringIO()) as out:
                    manage.run(["secrets-rebind"])
                self.assertIn("OIDC_CLIENT_SECRET", out.getvalue())
                self.assertIn(urllib.parse.urlsplit(self.idp.issuer).netloc, out.getvalue(), "says what it cleared")
                self.assertEqual(oidc.client_secret(db), "a new one (fictional)", "bound to the one set up now")
                self.assertFalse(ada.get("/api/settings/install/oidc").json()["secret_elsewhere"])
                said = [json.loads(crypto.dec(r["detail"])) for r in db.execute(
                    "SELECT detail FROM activity WHERE actor='command line' AND action='settings.install' AND detail IS NOT NULL")]
                self.assertTrue(any(d.get("setting") == "OIDC_CLIENT_SECRET" for d in said), said)
                db.close()
        finally:
            other.stop()

    def test_an_environments_secret_bound_where_the_keys_cant_read_isnt_sent(self):   # #1553
        """A binding this install's keys can't open: said once in the log, the secret sent nowhere and the binding left
        as it is (never taken for unbound), until the command line binds it again."""
        import base64
        self.set_up()
        db = dbm.connect()
        bad = crypto.FIELD + base64.b64encode(b"\0\0\0\0" + b"x" * 40).decode()
        dbm.meta_set(db, oidc.SECRET_ENV_META, bad)
        oidc._said.clear()
        with mock.patch.dict(os.environ, {"OIDC_CLIENT_SECRET": SECRET}):
            with self.assertLogs("sanguity.oidc", "WARNING") as logs:
                self.assertEqual(oidc.client_secret(db), "")
                self.assertEqual(oidc.client_secret(db), "")
                self.assertTrue(oidc.secret_elsewhere(db))
            self.assertEqual(len(logs.output), 1, "said once")
            self.assertNotIn(SECRET, logs.output[0])
            self.assertEqual(dbm.meta_get(db, oidc.SECRET_ENV_META), bad, "not bound again unasked")
            with redirect_stdout(io.StringIO()) as out:
                manage.run(["secrets-rebind"])
            self.assertEqual(oidc.client_secret(db), SECRET)
            # (#1718's review) what it says it cleared is the binding's own marker, not another module's sentence
            self.assertIn("OIDC_CLIENT_SECRET: no longer bound to (a binding this install's keys can't read). It goes to "
                          "the sign-in provider set up at its next use", out.getvalue())
            self.assertNotIn("saved settings", out.getvalue())
        db.close()

    def test_a_saved_secret_dropped_under_the_environments_is_logged(self):   # #1553
        """The page's saved secret, under the environment's, removed as the issuer moves: in Install activity."""
        other = FakeOIDC(client_id="sanguity-test").start()
        try:
            ada = self.set_up()
            db = dbm.connect()
            last = db.execute("SELECT MAX(id) FROM activity").fetchone()[0]
            with mock.patch.dict(os.environ, {"OIDC_CLIENT_SECRET": SECRET}):
                r = ada.put("/api/settings/install/oidc", json={"issuer": other.issuer}, headers=H)
                self.assertEqual(r.status_code, 200, r.text)
            self.assertIsNone(dbm.meta_get(db, oidc.SECRET_META))
            said = [json.loads(crypto.dec(r["detail"])) for r in db.execute(
                "SELECT detail FROM activity WHERE action='settings.install' AND detail IS NOT NULL AND id>?", (last,))]
            db.close()
            self.assertTrue(any(d.get("setting") == "oidc.secret" for d in said), said)
        finally:
            other.stop()

    def test_the_environments_secret_is_kept_for_the_issuer_set_up_before_its_first_sign_in(self):   # #1553
        """Changing the issuer before the environment's secret was ever sent (an install just upgraded): it's kept for
        the issuer set up then, not for the one an admin points it at."""
        other = FakeOIDC(client_id="sanguity-test").start()
        try:
            ada = self.set_up()
            with mock.patch.dict(os.environ, {"OIDC_CLIENT_SECRET": SECRET}):
                r = ada.put("/api/settings/install/oidc", json={"issuer": other.issuer}, headers=H)
                self.assertEqual(r.status_code, 200, r.text)
                self.assertTrue(r.json()["secret_elsewhere"])
                db = dbm.connect()
                self.assertEqual(oidc.client_secret(db), "", "not for the new issuer")
                db.close()
        finally:
            other.stop()

    def test_each_setting_is_checked_and_each_change_needs_the_fresh_check(self):
        ada = self.set_up()
        for body, said in (({"issuer": "https://idp.test/?x=1"}, "https://"), ({"scopes": "email profile"}, "openid"),
                           ({"client_id": "has space"}, "spaces"), ({"label": "x" * 41}, "40")):
            r = ada.put("/api/settings/install/oidc", json=body, headers=H)
            self.assertEqual(r.status_code, 400, body)
            self.assertIn(said, r.json()["detail"])
        with mock.patch.object(oidc.config, "CONNECT_ALLOW_HTTP", False):
            self.assertIn("https://", ada.put("/api/settings/install/oidc", json={"issuer": "http://idp.test"}, headers=H).json()["detail"])
        db = dbm.connect()
        db.execute("UPDATE sessions SET verified_at=0 WHERE user_id=?", (self.uid["ada"],))
        db.close()
        self.assertEqual(ada.put("/api/settings/install/oidc", json={"label": "Keycloak"}, headers=H).json()["detail"], "reauth_required")
        r = ada.post("/api/settings/install/oidc/test", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["keys"], 2)
        self.assertEqual(self.signed_in("kim").get("/api/settings/install/oidc").status_code, 403)

    # ------------------------------------------------------------ OIDC only
    def test_oidc_only_needs_the_admins_own_sign_in_and_server_manage_turns_it_off(self):
        ada = self.set_up()
        r = ada.put("/api/settings/install/oidc", json={"only": True}, headers=H)
        self.assertEqual(r.status_code, 409)
        self.assertIn("yourself first", r.json()["detail"])
        self.assertFalse(ada.get("/api/settings/install/oidc").json()["may_go_only"])
        # ada links her own (signing in with the provider as she does), then it may go on
        self.idp.person = {"sub": "ada-subject-1"}
        r = ada.post("/api/me/oidc/start", json={"password": PW["ada"]}, headers=H)
        back = q(self.idp.authorize(r.json()["url"]))
        self.assertEqual(ada.post("/api/login/oidc/return", json={"code": back["code"], "state": back["state"]}, headers=H).status_code, 200)
        self.assertTrue(ada.get("/api/settings/install/oidc").json()["may_go_only"])
        self.assertEqual(ada.put("/api/settings/install/oidc", json={"only": True}, headers=H).status_code, 200)
        self.assertEqual(client().get("/api/login/oidc").json(), {"label": "Authentik (fictional)", "only": True})
        r = client().post("/api/login", json={"username": "kim", "password": PW["kim"]}, headers=H)
        self.assertEqual(r.status_code, 403)
        self.assertIn("signs in with Authentik (fictional) only", r.json()["detail"])
        self.assertEqual(client().post("/api/login/passkey/options", json={}, headers=H).status_code, 403)
        # the provider can't be changed under it, nor ada's only identity unlinked
        self.assertEqual(ada.put("/api/settings/install/oidc", json={"issuer": "https://idp.elsewhere.test"}, headers=H).status_code, 409)
        self.assertEqual(ada.put("/api/settings/install/oidc", json={"secret": "another"}, headers=H).status_code, 409)
        iid = ada.get("/api/me/oidc").json()["identities"][0]["id"]
        self.assertEqual(ada.request("DELETE", f"/api/me/oidc/{iid}", headers=H).status_code, 409)
        # her OIDC sign-in still works, with her code after it
        self.idp.person = {"sub": "ada-subject-1"}
        c, r = self.oidc_sign_in()
        self.assertTrue(r.json()["two_factor"])
        # the way back: python -m server.manage oidc-only off
        with redirect_stdout(io.StringIO()) as out:
            manage.run(["oidc-only", "off"])
        self.assertIn("is off", out.getvalue())
        self.assertEqual(client().post("/api/login", json={"username": "kim", "password": PW["kim"]}, headers=H).status_code, 200)
        self.assertFalse(client().get("/api/login/oidc").json()["only"])

    def test_oidc_only_needs_a_way_to_confirm_its_you(self):   # #1187's review
        """A provider whose ID tokens say nothing of when it signed its person in never passes a fresh check (#1187):
        OIDC only goes on only for an admin with a code or a passkey, or once the provider says when."""
        db = dbm.connect()
        secret = db.execute("SELECT totp_secret FROM users WHERE id=?", (self.uid["ada"],)).fetchone()[0]
        ada = self.set_up()
        db.execute("UPDATE users SET totp_secret=NULL WHERE id=?", (self.uid["ada"],))   # (one sign-in for ada: her password)
        solo = mock.patch.object(accounts, "solo_install", return_value=True)   # (a one-person install)
        solo.start()
        try:
            self.idp.person, self.idp.token = {"sub": "ada-subject-1"}, {"auth_time": None}
            r = ada.post("/api/me/oidc/start", json={"password": PW["ada"]}, headers=H)
            back = q(self.idp.authorize(r.json()["url"]))
            self.assertEqual(ada.post("/api/login/oidc/return", json={"code": back["code"], "state": back["state"]}, headers=H).status_code, 200)
            r = ada.put("/api/settings/install/oidc", json={"only": True}, headers=H)
            self.assertEqual(r.status_code, 409, r.text)
            self.assertIn("auth_time", r.json()["detail"])
            self.idp.token = {}   # (it says now)
            self.assertEqual(self.oidc_sign_in()[1].status_code, 200)
            self.assertEqual(ada.put("/api/settings/install/oidc", json={"only": True}, headers=H).status_code, 200)
            # an ordinary sign-in without it changes nothing: OIDC Core makes auth_time required only when max_age is asked
            self.idp.token = {"auth_time": None}
            self.assertEqual(self.oidc_sign_in()[1].status_code, 200)
            db.execute("UPDATE users SET totp_secret=? WHERE id=?", (secret, self.uid["ada"]))
            r = ada.post("/api/me/2fa/off", json={"password": PW["ada"]}, headers=H)
            self.assertEqual((r.status_code, r.json()["detail"]), (403, "reauth_required"), "not the 409")
            # on, and the provider's fresh check comes back without it: her last code or passkey can't go, the same
            # dead end by another door
            r = ada.post("/api/me/reauth/oidc/start", headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(self.come_back(ada, r.json()["url"]).status_code, 401)
            r = ada.post("/api/me/2fa/off", json={"password": PW["ada"]}, headers=H)
            self.assertEqual(r.status_code, 409, r.text)
            self.assertIn("auth_time", r.json()["detail"])
            db.execute("UPDATE users SET totp_secret=NULL WHERE id=?", (self.uid["ada"],))
            pk = db.execute("INSERT INTO passkeys(user_id, credential_id, public_key, rp_id, name, created) VALUES(?,?,?,?,?,?)",
                            (self.uid["ada"], "c1187", b"k", "localhost", "Phone", 0)).lastrowid
            r = ada.request("DELETE", f"/api/me/passkeys/{pk}", json={"password": PW["ada"]}, headers=H)
            self.assertEqual(r.status_code, 409, r.text)
            self.assertIn("auth_time", r.json()["detail"])
            with redirect_stdout(io.StringIO()):
                manage.run(["oidc-only", "off"])
        finally:
            solo.stop()
            db.execute("DELETE FROM passkeys WHERE credential_id='c1187'")
            db.execute("UPDATE users SET totp_secret=? WHERE id=?", (secret, self.uid["ada"]))
            db.close()

    def test_with_oidc_only_nobody_is_held_at_a_password_change_and_no_password_is_reset(self):
        """A password that signs in nowhere needn't be replaced: an account marked to change its password signs in with
        the provider and isn't held; an admin's Reset password says passwords are off. OIDC only off, the mark holds again."""
        ada = self.set_up()
        self.idp.person = {"sub": "ada-subject-1"}
        r = ada.post("/api/me/oidc/start", json={"password": PW["ada"]}, headers=H)
        back = q(self.idp.authorize(r.json()["url"]))
        self.assertEqual(ada.post("/api/login/oidc/return", json={"code": back["code"], "state": back["state"]}, headers=H).status_code, 200)
        self.assertEqual(ada.put("/api/settings/install/oidc", json={"only": True}, headers=H).status_code, 200)
        self.link("kim", "kim-subject-1")
        db = dbm.connect()
        db.execute("UPDATE users SET must_change_pw=1 WHERE id=?", (self.uid["kim"],))
        db.close()
        try:
            self.idp.person = {"sub": "kim-subject-1"}
            c, r = self.oidc_sign_in()
            self.assertEqual(r.status_code, 200, r.text)
            self.assertFalse(r.json()["must_change_pw"])
            self.assertFalse(c.get("/api/me").json()["user"]["must_change_pw"])
            self.assertEqual(c.get("/api/me/oidc").status_code, 200, "not held at a password change")
            self.assertEqual(c.get("/api/lab-names").status_code, 200)
            r = ada.patch(f"/api/users/{self.uid['kim']}", json={"reset_password": True}, headers=H)
            self.assertEqual(r.status_code, 409)
            self.assertIn("Passwords are off while Sign in with Authentik (fictional) only is on", r.json()["detail"])
            with redirect_stdout(io.StringIO()):
                manage.run(["oidc-only", "off"])
            self.assertEqual(c.get("/api/me/oidc").json()["detail"], "password_change_required", "off again: the mark holds")
            self.assertTrue(c.get("/api/me").json()["user"]["must_change_pw"])
        finally:
            db = dbm.connect()
            db.execute("UPDATE users SET must_change_pw=0 WHERE id=?", (self.uid["kim"],))
            db.close()

    def test_turning_the_provider_off_under_oidc_only_says_what_happens(self):   # #1711
        """Turning the sign-in provider off (or every outside connection) while Sign in with OIDC only is on is asked
        first, in words that match the sign-in rules then in force: nobody signs in, not with a password nor a passkey
        on its own, admins included; who's signed in stays so; and the command it names puts it back. With OIDC only
        off, nothing is asked."""
        ada = self.set_up()
        self.only_on(ada)
        for key, value in (("outside.signIn", False), ("outside.none", True)):
            with self.subTest(key):
                r = ada.put(f"/api/settings/install/{key}", json={"value": value}, headers=H)
                self.assertEqual(r.status_code, 409, r.text)
                said = r.json()["detail"]["confirm"]["message"]
                self.assertNotIn("unless they have a passkey", said)
                self.assertIn("nobody can sign in", said)
                self.assertIn("admins included", said)
                self.assertIn("not with a password, nor a passkey on its own", said)
                self.assertIn("Anyone signed in now stays signed in", said)
                self.assertIn(f"python -m server.manage config reset {key}", said)
                self.assertIn("python -m server.manage oidc-only off", said)
                r = ada.put(f"/api/settings/install/{key}", json={"value": value, "confirm": "lock them out"}, headers=H)
                self.assertEqual(r.status_code, 200, r.text)
                # what it said holds: no password, no passkey on its own, no provider; ada's session is still hers
                main.sec.throttle._fails.clear()
                self.assertEqual(client().post("/api/login", json={"username": "ada", "password": PW["ada"]}, headers=H).status_code, 403)
                self.assertEqual(client().post("/api/login/passkey/options", json={}, headers=H).status_code, 403)
                self.assertEqual(client().post("/api/login/passkey", json={"state": "x", "credential": {}}, headers=H).status_code, 403)
                self.assertIn("won't contact the sign-in provider", client().get("/api/login/oidc").json().get("off", ""))
                self.assertEqual(ada.get("/api/me").status_code, 200)
                # and the command it names puts the provider back
                with redirect_stdout(io.StringIO()) as out:
                    manage.run(["config", "reset", key])
                self.assertIn("is gone", out.getvalue())
                settings.forget_saved()   # (the running app reads it again within a few seconds: at once here)
                oidc._cache.clear()   # (and asks the provider again once its failure has aged: at once here)
                self.assertNotIn("off", client().get("/api/login/oidc").json())
                r = client().post("/api/login/oidc/start", headers=H)
                self.assertEqual(r.status_code, 200, r.text)
        with redirect_stdout(io.StringIO()):
            manage.run(["oidc-only", "off"])
        r = ada.put("/api/settings/install/outside.signIn", json={"value": False}, headers=H)
        self.assertEqual(r.status_code, 200, "OIDC only off: nothing to ask")
        self.assertEqual(ada.put("/api/settings/install/outside.signIn", json={"value": True}, headers=H).status_code, 200)

    def test_the_sign_in_page_while_the_saved_settings_cant_be_read(self):   # #1718's review
        """With the saved settings unreadable and none read yet (no outside connection is made), the sign-in page under
        OIDC only says so and the ways back that hold then: make the database readable, or oidc-only off (its Docker
        form too); never config set outside.signIn true, which would save over the admin's switches, nor the admin's
        page's words about switches and blocked hosts, nor the provider's host."""
        import sqlite3
        ada = self.set_up()
        self.only_on(ada)
        real = sqlite3.connect

        def busy(target, *a, **kw):   # the saved settings' own read-only read alone fails
            if "mode=ro" in str(target):
                raise sqlite3.OperationalError("database is locked")
            return real(target, *a, **kw)
        settings.forget_saved()
        self.addCleanup(settings.forget_saved)
        self.assertNotIn("off", client().get("/api/login/oidc").json())
        with (mock.patch.object(settings, "SAVED_SECONDS", 0),  # weakened: SAVED_SECONDS 0 only makes each read go to the database, as the test needs; nothing checked is skipped
              mock.patch.object(sqlite3, "connect", busy),
              mock.patch.dict(settings._saved, good=None), redirect_stdout(io.StringIO())):
            p = client().get("/api/login/oidc").json()
        said = p.get("off", "")
        self.assertIn("won't contact the sign-in provider: the saved settings can't be read just now", said)
        self.assertNotIn("config set outside.signIn", said)
        self.assertNotIn("switches and blocked hosts", said)
        self.assertIn("readable", said.split("can't be read just now", 1)[1])
        self.assertIn("python -m server.manage oidc-only off", said)
        self.assertIn("docker compose run --rm app python -m server.manage oidc-only off", said)
        self.assertNotIn(urllib.parse.urlsplit(self.idp.issuer).netloc, json.dumps(p), "(#1592) its host not named")
        self.assertNotIn("off", client().get("/api/login/oidc").json(), "readable again")

    def test_the_sign_in_page_when_the_providers_switch_doesnt_read_back(self):   # #1735
        """Under Sign in with OIDC only, a saved outside.signIn row that doesn't read back keeps the provider off (its
        strictest), so nobody signs in: the sign-in page says so and the ways back, oidc-only off or saving the switch
        again, never the provider's host; the command it names brings the provider back."""
        ada = self.set_up()
        self.only_on(ada)

        def put_row(text):
            db = dbm.connect()
            db.execute(f"DELETE FROM settings WHERE key='outside.signIn' AND {settings.INSTALL_ROWS}")
            if text is not None:
                db.execute("INSERT INTO settings(key, value, changed) VALUES('outside.signIn', ?, 0)", (text,))
            db.close()
            settings.forget_saved()
        self.addCleanup(put_row, None)
        put_row("{not json")
        with redirect_stdout(io.StringIO()):
            p = client().get("/api/login/oidc").json()
        said = p.get("off", "")
        self.assertIn("won't contact the sign-in provider: Sign-in provider is off under Outside connections", said)
        self.assertIn("python -m server.manage oidc-only off", said)
        self.assertIn("python -m server.manage config set outside.signIn true", said)
        self.assertNotIn(urllib.parse.urlsplit(self.idp.issuer).netloc, json.dumps(p), "(#1592) its host not named")
        main.sec.throttle._fails.clear()
        self.assertEqual(client().post("/api/login", json={"username": "ada", "password": PW["ada"]}, headers=H).status_code, 403)
        with redirect_stdout(io.StringIO()):
            manage.run(["config", "set", "outside.signIn", "true"])
        settings.forget_saved()   # (the running app reads it again within a few seconds: at once here)
        oidc._cache.clear()
        self.assertNotIn("off", client().get("/api/login/oidc").json(), "saved again: the provider back")

    def test_blocking_the_providers_host_under_oidc_only_is_asked_first(self):   # #1719
        """Under Sign in with OIDC only, a Blocked hosts change that would cover the provider's host (whatever its port,
        or its address written another way) is asked first, as turning the provider off is: nobody can sign in, admins
        included, not with a password nor a passkey on its own; and the command it names, which puts back the hosts
        blocked before, lets the provider sign in again. A block of another host, a block already there, and any block
        with OIDC only off: nothing asked."""
        def blocks(value, **more):
            return ada.put("/api/settings/install/outside.blocked", json={"value": value, **more}, headers=H)

        def unblock_all():
            db = dbm.connect()
            db.execute(f"DELETE FROM settings WHERE key='outside.blocked' AND {settings.INSTALL_ROWS}")
            db.close()
            settings.forget_saved()
        self.addCleanup(unblock_all)
        ada = self.set_up()
        self.only_on(ada)
        host = oidc.net.host_of(self.idp.issuer)   # 127.0.0.1:port
        self.assertEqual(blocks(["unrelated.example.org"]).status_code, 200, "another host: nothing asked")
        for covering in ([host], ["127.0.0.1:9"], ["[::ffff:127.0.0.1]"]):
            with self.subTest(covering):
                value = ["unrelated.example.org", *covering]
                r = blocks(value)
                self.assertEqual(r.status_code, 409, r.text)
                ask = r.json()["detail"]["confirm"]
                said = ask["message"]
                self.assertEqual(ask["type"], "lock them out")
                self.assertIn("nobody can sign in", said)
                self.assertIn("admins included", said)
                self.assertIn("not with a password, nor a passkey on its own", said)
                self.assertIn("Anyone signed in now stays signed in", said)
                self.assertIn("python -m server.manage config set outside.blocked '[\"unrelated.example.org\"]'", said)
                self.assertIn("python -m server.manage oidc-only off", said)
                settings.forget_saved()
                self.assertEqual(settings.install_value("outside.blocked"), ["unrelated.example.org"], "not blocked until confirmed")
                r = blocks(value, confirm="lock them out")
                self.assertEqual(r.status_code, 200, r.text)
                # what it said holds: no provider, no password; ada's session is still hers
                main.sec.throttle._fails.clear()
                self.assertEqual(client().post("/api/login", json={"username": "ada", "password": PW["ada"]}, headers=H).status_code, 403)
                self.assertIn("off", client().get("/api/login/oidc").json())
                self.assertEqual(ada.get("/api/me").status_code, 200)
                r = blocks(value + ["other.example.org"])
                self.assertEqual(r.status_code, 200, "already blocked: nothing more to ask")
                # the command it names puts back the hosts blocked before
                with redirect_stdout(io.StringIO()):
                    manage.run(["config", "set", "outside.blocked", json.dumps(["unrelated.example.org"])])
                settings.forget_saved()   # (the running app reads it again within a few seconds: at once here)
                oidc._cache.clear()
                self.assertNotIn("off", client().get("/api/login/oidc").json())
                r = client().post("/api/login/oidc/start", headers=H)
                self.assertEqual(r.status_code, 200, r.text)
        unblock_all()
        r = blocks([host])
        self.assertEqual(r.status_code, 409, "with none blocked before, the way back is the reset")
        self.assertIn("python -m server.manage config reset outside.blocked", r.json()["detail"]["confirm"]["message"])
        with redirect_stdout(io.StringIO()):
            manage.run(["oidc-only", "off"])
        self.assertEqual(blocks([host]).status_code, 200, "OIDC only off: nothing to ask")

    # ------------------------------------------------------------ #1109's security review
    def only_on(self, ada):
        """ada's own identity linked (her sign-in there works), then Sign in with OIDC only on."""
        self.idp.person = {"sub": "ada-subject-1"}
        r = ada.post("/api/me/oidc/start", json={"password": PW["ada"]}, headers=H)
        back = q(self.idp.authorize(r.json()["url"]))
        self.assertEqual(ada.post("/api/login/oidc/return", json={"code": back["code"], "state": back["state"]}, headers=H).status_code, 200)
        self.assertEqual(ada.put("/api/settings/install/oidc", json={"only": True}, headers=H).status_code, 200)

    def test_oidc_only_the_provider_stands_in_for_the_password_and_the_password_confirms_nothing(self):
        """With OIDC only on, two-factor sign-in required and a provider that doesn't say two factors, an account with no
        second factor can still set one up: the provider's fresh check (signed in again now) stands in for the password;
        a sign-in's own freshness doesn't, and the password passes no fresh check."""
        ada = self.set_up()
        self.only_on(ada)
        self.link("kim", "kim-subject-1")
        db = dbm.connect()
        dbm.meta_set(db, "require_2fa", "1")
        db.close()
        self.idp.person = {"sub": "kim-subject-1"}
        c, r = self.oidc_sign_in()
        self.assertTrue(c.get("/api/me").json()["user"]["needs_two_factor"])
        self.assertEqual(c.post("/api/me/2fa/start", json={"password": ""}, headers=H).json()["detail"], "reauth_required",
                         "just signed in isn't a fresh check that stands in for the password")
        self.assertEqual(c.post("/api/me/2fa/start", json={"password": PW["kim"]}, headers=H).json()["detail"], "reauth_required")
        r = ada.post("/api/me/reauth", json={"secret": PW["ada"]}, headers=H)
        self.assertEqual(r.status_code, 403)
        self.assertIn("Passwords are off", r.json()["detail"])
        # the provider's fresh check: signed in again there now
        r = c.post("/api/me/reauth/oidc/start", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((q(r.json()["url"])["prompt"], q(r.json()["url"])["max_age"]), ("login", "0"))
        self.idp.token = {"auth_time": int(time.time()) - 3600}   # a provider that didn't ask again: refused
        r = self.come_back(c, r.json()["url"])
        self.assertEqual(r.status_code, 401)
        self.assertIn("didn't ask you to sign in again", r.json()["detail"])
        url = c.post("/api/me/reauth/oidc/start", headers=H).json()["url"]
        self.idp.token = {"auth_time": int(time.time()) - 60}   # (#1109's recheck) a sign-in a minute before the check: refused too
        r = self.come_back(c, url)
        self.assertEqual(r.status_code, 401)
        self.idp.token = {}
        self.idp.person = {"sub": "ada-subject-1"}   # someone else's identity: refused
        r = self.come_back(c, c.post("/api/me/reauth/oidc/start", headers=H).json()["url"])
        self.assertEqual(r.status_code, 403)
        self.idp.person = {"sub": "kim-subject-1"}
        r = self.come_back(c, c.post("/api/me/reauth/oidc/start", headers=H).json()["url"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["reauth"])
        r = c.post("/api/me/2fa/start", json={"password": ""}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("secret", r.json())
        with redirect_stdout(io.StringIO()):
            manage.run(["oidc-only", "off"])
        self.assertEqual(c.post("/api/me/2fa/start", json={"password": ""}, headers=H).status_code, 403, "off: the password again")

    def test_over_https_the_browser_cookie_is_a_host_cookie_a_plain_one_isnt_read(self):
        """(#1109's review) A sanguity_oidc cookie planted for /api/login/oidc (by a sibling name, or plain HTTP) can't bind
        someone's sign-in: over HTTPS the cookie is __Host-sanguity_oidc at /, Secure, and only it is read."""
        from server import routes_oidc
        self.set_up()
        self.link("kim", "kim-subject-1")
        with mock.patch.object(routes_oidc, "_secure", lambda request: True):
            c = client()
            r = c.post("/api/login/oidc/start", headers=H)
            cookie = r.headers["set-cookie"]
            self.assertTrue(cookie.startswith("__Host-sanguity_oidc="), cookie)
            self.assertIn("Path=/;", cookie)
            self.assertIn("Secure", cookie)
            value = cookie.split(";")[0].split("=", 1)[1]
            back = q(self.idp.authorize(r.json()["url"]))
            planted = client()
            planted.cookies.set("sanguity_oidc", value, path="/api/login/oidc")
            r = planted.post("/api/login/oidc/return", json={"code": back["code"], "state": back["state"]}, headers=H)
            self.assertEqual(r.status_code, 401)
            self.assertIn("another browser", r.json()["detail"])
            c, url = self.start(client())
            value = c.cookies.get("__Host-sanguity_oidc")
            back = q(self.idp.authorize(url))
            ok = client()
            ok.cookies.set("__Host-sanguity_oidc", value)
            self.assertEqual(ok.post("/api/login/oidc/return", json={"code": back["code"], "state": back["state"]}, headers=H).status_code, 200)

    def test_starts_group_by_address_and_only_an_accounts_own_are_throttled(self):
        """(#1109's recheck) A sign-in's start, from anyone, is never refused, from however many at one address (behind
        a reverse proxy, every visitor's); an IPv6 /64 is one address. Links and fresh checks at the provider are an
        account's own, throttled per account: past STARTS_MOST that account waits, not the address."""
        self.assertEqual(oidc.address_group("2001:db8:1:2::1"), oidc.address_group("2001:db8:1:2:ffff::9"))
        self.assertNotEqual(oidc.address_group("2001:db8:1:2::1"), oidc.address_group("2001:db8:1:3::1"))
        self.assertEqual(oidc.address_group("::ffff:203.0.113.5"), "203.0.113.5")
        p = oidc._Pending()
        p.MAX = 31
        e = lambda ip, uid=None: {"expires": time.time() + 60, "ip": ip, "uid": uid}
        p.add("real", e("198.51.100.7"))
        for i in range(oidc.STARTS_MOST + 5):   # anonymous, one /64: none refused
            p.add(f"v6-{i}", e(f"2001:db8:1:2::{i + 1:x}"))
        self.assertIsNotNone(p.take("real"), "the flood dropped only its own")
        self.assertIsNotNone(p.take(f"v6-{oidc.STARTS_MOST + 4}"))
        p.MAX = 1000   # (room: what follows is the account's own limits)
        for i in range(oidc.STARTS_MOST):
            p.add(f"kim-{i}", e("198.51.100.7", uid=2))
        with self.assertRaises(oidc.OidcError) as got:
            p.add("kim-again", e("203.0.113.1", uid=2))   # another address: still kim's
        self.assertEqual(got.exception.status, 429)
        p.add("lee", e("198.51.100.7", uid=3))   # the same address, another account: not held up
        self.assertEqual(sum(1 for v in p._p.values() if v["group"] == "account 2"), p.PER_ACCOUNT)
        # and the routes: anonymous starts never refused; an account's links and checks its own
        self.set_up()
        oidc.pending.clear()
        for _ in range(oidc.STARTS_MOST + 5):
            self.assertEqual(client().post("/api/login/oidc/start", headers=H).status_code, 200)
        self.link("kim", "kim-subject-1")
        kim = self.signed_in("kim")
        for _ in range(oidc.STARTS_MOST):
            self.assertEqual(kim.post("/api/me/reauth/oidc/start", headers=H).status_code, 200)
        self.assertEqual(kim.post("/api/me/reauth/oidc/start", headers=H).status_code, 429)
        self.assertEqual(client().post("/api/login/oidc/start", headers=H).status_code, 200, "the address isn't held up")

    def test_an_address_carrying_an_ipv4_one_is_grouped_by_it(self):   # #1111
        """6to4 (2002::/16) and Teredo (2001::/32) addresses carry their host's IPv4 address: grouped by it, as a mapped
        one is, not by /64 (a host has a /48 of 6to4 /64s)."""
        self.assertEqual(oidc.address_group("2002:cb00:7105::1"), "203.0.113.5")
        self.assertEqual(oidc.address_group("2002:cb00:7105:ffff::9"), "203.0.113.5")
        self.assertEqual(oidc.address_group("2001:0:4136:e378:8000:63bf:3fff:fdd2"), "192.0.2.45")   # RFC 4380's example
        self.assertEqual(oidc.address_group("2001:db8:1:2::1"), "2001:db8:1:2::/64")

    def test_the_accounts_start_times_are_swept_not_rebuilt_on_every_start(self):   # #1111
        """The start times kept per account are swept of old ones at most every SWEEP seconds, and never more than MAX
        accounts' are kept, the longest idle going first."""
        p = oidc._Pending()
        p.MAX = 50
        now = [1_000_000.0]
        e = lambda uid: {"expires": now[0] + 600, "ip": "198.51.100.7", "uid": uid}
        with mock.patch.object(oidc.time, "time", lambda: now[0]):
            for uid in range(1, 41):
                p.add(f"s{uid}", e(uid))
            rebuilt = []
            real = p._sweep
            p._sweep = lambda t: (rebuilt.append(t), real(t))
            now[0] += oidc.STATE_TTL + 1   # every one of those old now
            for uid in range(41, 61):
                p.add(f"t{uid}", e(uid))
            self.assertEqual(len(rebuilt), 20)   # (asked each time; it does the work once)
            self.assertEqual(set(p._starts), {f"account {u}" for u in range(41, 61)}, "the old ones went, at the first sweep")
            for uid in range(61, 101):   # within SWEEP of the last: kept to MAX all the same, the longest idle going
                now[0] += 0.01
                p.add(f"u{uid}", e(uid))
            self.assertLessEqual(len(p._starts), p.MAX + 1)
            self.assertIn("account 100", p._starts)
            self.assertNotIn("account 41", p._starts)

    def test_only_two_factors_count_as_two(self):
        """(#1109's recheck) Methods of two factors (knowledge, possession, inherence) count; two of one factor, or one
        with methods that say nothing of factors (user, pop, rba, geo, mca, wia, unknown), don't."""
        for amr in (["pwd", "rba"], ["pwd", "geo"], ["pwd", "user"], ["swk", "pop"], ["pwd", "pin"], ["otp", "sms"],
                    ["pwd", "mca", "wia"], ["otp"], ["fpt", "face"], ["pwd", "made-up"]):
            self.assertFalse(oidc.multi_factor({"amr": amr}, ""), amr)
        for amr in (["pwd", "otp"], ["pin", "hwk"], ["swk", "fpt"], ["kba", "sc", "rba"], ["mfa"]):
            self.assertTrue(oidc.multi_factor({"amr": amr}, ""), amr)
        self.assertTrue(oidc.multi_factor({"amr": ["pwd"], "acr": "gold"}, "gold"))
        self.assertFalse(oidc.multi_factor({"amr": ["pwd"], "acr": "gold"}, ""))

    def test_an_admins_link_is_told_to_its_person_and_shows_the_providers_name_once_used(self):
        ada = self.set_up()
        with self.assertLogs("sanguity.security", "INFO") as seen:
            self.assertEqual(ada.post(f"/api/users/{self.uid['kim']}/oidc", json={"subject": "kim-subject-1"}, headers=H).status_code, 200)
        self.assertTrue(any('"event":"oidc.link"' in m and '"user":"kim"' in m and '"by":"ada"' in m for m in seen.output), seen.output)
        kim = self.signed_in("kim")
        got = kim.get("/api/me/oidc").json()["identities"][0]
        self.assertEqual((got["linked_by_admin"], got["linked_by"], got["name"], got["last_used"]), (True, "ada", None, None))
        self.idp.person = {"sub": "kim-subject-1", "email": "kim@idp.example (fictional)"}
        c, r = self.oidc_sign_in()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(kim.get("/api/me/oidc").json()["identities"][0]["name"], "kim@idp.example (fictional)")
        listed = {u["username"]: u["oidc"] for u in ada.get("/api/users").json()}
        self.assertEqual(listed["kim"][0]["name"], "kim@idp.example (fictional)", "the admin sees whose it turned out to be")

    def test_the_client_secret_is_resealed_by_a_key_rotation(self):
        from server import config
        self.set_up()
        db = dbm.connect()
        before = dbm.meta_get(db, oidc.SECRET_META)
        crypto.add_key(config.KEY_FILE)   # (kept: everything is sealed with it below, as the app does as it starts)
        crypto.keyring.reset()
        self.assertTrue(crypto.field_needs_resealing(before))
        atrest.seal_everything(db)
        after = dbm.meta_get(db, oidc.SECRET_META)
        self.assertNotEqual(after, before)
        self.assertFalse(crypto.field_needs_resealing(after))
        self.assertEqual(oidc.client_secret(db), SECRET)
        db.close()

    def test_a_secret_the_keys_cant_open_or_an_unclosed_bracket_answers_no_500(self):   # #1529
        """A saved client secret this install's keys can't open is as none saved (said once in the log, never its value):
        the sign-in ends in the provider's refusal, said plainly, and the page shows none saved. An issuer whose address
        can't be parsed (an unclosed IPv6 bracket) gets the field's own message."""
        import base64
        ada = self.set_up()
        self.link("kim", "kim-subject-1")
        db = dbm.connect()
        dbm.meta_set(db, oidc.SECRET_META, crypto.FIELD + base64.b64encode(b"\0\0\0\0" + b"x" * 40).decode())   # a removed key's
        oidc._said.clear()
        with self.assertLogs("sanguity.oidc", "WARNING") as logs:
            self.assertEqual(oidc.client_secret(db), "")
            self.assertEqual(oidc.client_secret(db), "")
        self.assertEqual(len(logs.output), 1, "said once")
        dbm.meta_set(db, oidc.SECRET_META, crypto.FIELD + "not base64 at all!")
        self.assertEqual(oidc.client_secret(db), "")
        db.close()
        self.assertIsNone(ada.get("/api/settings/install/oidc").json()["secret"], "as none saved: set it again")
        c, r = self.oidc_sign_in()
        self.assertEqual(r.status_code, 502, r.text)
        self.assertIn("refused Sanguity's client ID or secret", r.json()["detail"])
        for issuer in ("https://[::1", "https://[not-an-address]/realm"):
            r = ada.put("/api/settings/install/oidc", json={"issuer": issuer}, headers=H)
            self.assertEqual(r.status_code, 400, r.text)
            self.assertIn("full https:// address", r.json()["detail"])

    def test_restoring_keeps_todays_provider_and_identities(self):   # (the access tables, test_backups has the restore)
        from server import backup
        self.assertIn("oidc_identities", backup.ACCESS_TABLES)
        self.assertTrue({"oidc", "oidc.secret", oidc.SECRET_ENV_META} <= set(backup.ACCESS_META))


    def test_the_environment_may_manage_the_provider_opt_in(self):
        """#1158 (the owner's decision: env-managed, opt-in): each field has a variable; while one is set it keeps winning
        (never taken in), the page is told which locks it and a change to it is refused (409); the client secret may come
        from a file (OIDC_CLIENT_SECRET_FILE, a Docker secret), read at each use, so a rotated one applies; a value the
        page wouldn't take, or a file that can't be read, is as if unset, but an issuer is none then, never the page's
        (#1714's review). Unset again, the page's own is back."""
        ada = self.set_up()
        path = os.path.join(TMP, "oidc-secret")
        with open(path, "w") as f:
            f.write("rotated secret one\n")
        env = {"OIDC_BUTTON": "Keycloak (fictional, managed)", "OIDC_SCOPES": "openid email", "OIDC_CLIENT_SECRET_FILE": path,
               "OIDC_ISSUER": "not an address at all"}
        with mock.patch.dict(os.environ, env):
            d = ada.get("/api/settings/install/oidc").json()
            self.assertEqual(d["managed"], {"label": "OIDC_BUTTON", "scopes": "OIDC_SCOPES", "secret": "OIDC_CLIENT_SECRET_FILE",
                                            "issuer": "OIDC_ISSUER"})
            self.assertEqual((d["label"], d["scopes"], d["issuer"], d["secret"], d["secret_env"]),
                             ("Keycloak (fictional, managed)", "openid email", "", "environment", "OIDC_CLIENT_SECRET_FILE"))
            os.environ.pop("OIDC_ISSUER")   # (the page's issuer again, for the secret to go to; put back as the block ends)
            db = dbm.connect()
            self.assertEqual(oidc.client_secret(db), "rotated secret one")
            with open(path, "w") as f:
                f.write("rotated secret two")
            self.assertEqual(oidc.client_secret(db), "rotated secret two", "read at each use")
            for body in ({"label": "Another"}, {"secret": "x"}, {"scopes": "openid"}):
                r = ada.put("/api/settings/install/oidc", json=body, headers=H)
                self.assertEqual(r.status_code, 409, body)
                self.assertIn("managed by the server's environment", r.json()["detail"])
            r = ada.put("/api/settings/install/oidc", json={"acr": "mfa"}, headers=H)   # one it doesn't manage: the page's
            self.assertEqual(r.status_code, 200, r.text)
            self.assertNotIn("Keycloak", dbm.meta_get(db, oidc.OIDC_META), "what it manages isn't saved over the page's")
            os.unlink(path)
            self.assertNotIn("secret", ada.get("/api/settings/install/oidc").json()["managed"], "a file that can't be read: unset")
            db.close()
        d = ada.get("/api/settings/install/oidc").json()
        self.assertEqual((d["label"], d["secret"], d["managed"]), ("Authentik (fictional)", "install", {}))
        self.assertEqual(ada.put("/api/settings/install/oidc", json={"acr": ""}, headers=H).status_code, 200)

    def test_a_named_file_that_cant_be_read_never_lets_passwords_back_in(self):   # #1714
        """OIDC_ONLY_FILE naming a file that can't be read keeps Sign in with OIDC only on (so password sign-in stays
        refused), and says so in the log, never its contents. OIDC_ISSUER_FILE that can't be read keeps the issuer last
        read from it; with none read yet, signing in with the provider is off and the sign-in page says why, while
        OIDC only stays on: passwords aren't let back in either way."""
        import contextlib
        self.idp.person = {"sub": "ada-subject-1"}
        self.link("ada", "ada-subject-1")
        where = os.path.join(TMP, "env-1714")
        os.makedirs(where, exist_ok=True)

        def password():
            main.sec.throttle._fails.clear()
            return client().post("/api/login", json={"username": "kim", "password": PW["kim"]}, headers=H).status_code

        def said(fn):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                got = fn()
            return got, out.getvalue()
        # OIDC_ONLY_FILE: missing, a folder, a file without read permission; the rest of the provider in the environment
        base = {"OIDC_ISSUER": self.idp.issuer, "OIDC_CLIENT_ID": "sanguity-test", "OIDC_CLIENT_SECRET": SECRET}
        unreadable = os.path.join(where, "no-read")
        with open(unreadable, "w") as f:
            f.write("0")
        os.chmod(unreadable, 0)
        self.addCleanup(os.chmod, unreadable, 0o600)
        for what, path in (("missing", os.path.join(where, "only-missing")), ("a folder", where), ("no permission", unreadable)):
            with self.subTest(what), mock.patch.dict(os.environ, {**base, "OIDC_ONLY_FILE": path}):
                if what == "no permission" and os.access(path, os.R_OK):
                    continue   # (run as root: every file can be read)
                got, log = said(password)
                self.assertEqual(got, 403, "OIDC only stays on")
                self.assertIn(f"OIDC_ONLY_FILE names {path}, which can't be read", log)
                self.assertIn("Sign in with OIDC only stays on", log)
                self.assertTrue(client().get("/api/login/oidc").json()["only"])
                self.assertEqual(client().post("/api/login/passkey/options", json={}, headers=H).status_code, 403)
        with mock.patch.dict(os.environ, {**base, "OIDC_ONLY": "of"}):   # a value it doesn't take: on, as unreadable
            got, log = said(password)
            self.assertEqual(got, 403, "a value it doesn't take keeps it on too")
            self.assertIn("OIDC_ONLY in the environment isn't one Sanguity takes", log)
            self.assertIn("Sign in with OIDC only stays on", log)
        with mock.patch.dict(os.environ, {**base, "OIDC_ONLY": "0"}):
            self.assertEqual(password(), 200, "set to off, as written: passwords sign in")
        # OIDC_ISSUER_FILE: read once, then unreadable: the issuer last read stays in force
        issuer = os.path.join(where, "issuer")
        with open(issuer, "w") as f:
            f.write(self.idp.issuer + "\n")
        env = {"OIDC_ISSUER_FILE": issuer, "OIDC_CLIENT_ID": "sanguity-test", "OIDC_CLIENT_SECRET": SECRET, "OIDC_ONLY": "1"}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(password(), 403)
            os.unlink(issuer)
            got, log = said(password)
            self.assertEqual(got, 403)
            self.assertIn("OIDC_ISSUER_FILE names", log)
            self.assertNotIn(self.idp.issuer, log, "never its contents")
            self.assertNotIn("off", client().get("/api/login/oidc").json(), "the provider as it was")
            c, r = self.oidc_sign_in()
            self.assertEqual(r.status_code, 200, r.text)
        # ... and with none read yet: the provider is off for signing in, said, and passwords still don't sign in
        env["OIDC_ISSUER_FILE"] = os.path.join(where, "issuer-never-there")
        with mock.patch.dict(os.environ, env):
            got, log = said(password)
            self.assertEqual(got, 403)
            self.assertIn("signing in with the provider is off until it can be read", log)
            page = client().get("/api/login/oidc").json()
            self.assertTrue(page["only"])
            self.assertIn("OIDC_ISSUER_FILE", page.get("off", ""))
            self.assertIn("can't be read", page["off"])
            self.assertNotIn(where, json.dumps(page), "the sign-in page is anyone's: no path")
            self.assertNotEqual(client().post("/api/login/oidc/start", headers=H).status_code, 200)

    def test_a_value_that_fails_its_check_or_an_empty_file_never_lets_passwords_back_in(self):   # #1714's review
        """An issuer the environment sets (or its file holds) that the page wouldn't take is none, never the page's:
        signing in with the provider is off, said in the log and on the sign-in page, and Sign in with OIDC only still
        refuses passwords. An empty OIDC_ONLY_FILE (a file being written again) keeps OIDC only on; an empty
        OIDC_ISSUER_FILE is as one that can't be read."""
        import contextlib
        where = os.path.join(TMP, "env-1714-review")
        os.makedirs(where, exist_ok=True)

        def password():
            main.sec.throttle._fails.clear()
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                got = client().post("/api/login", json={"username": "kim", "password": PW["kim"]}, headers=H).status_code
            return got, out.getvalue()

        def holding(name, text):
            p = os.path.join(where, name)
            with open(p, "w") as f:
                f.write(text)
            return p
        on = {"OIDC_CLIENT_ID": "sanguity-test", "OIDC_CLIENT_SECRET": SECRET, "OIDC_ONLY": "1"}
        for what, env, says, var in (
                ("an issuer that isn't an address", {"OIDC_ISSUER": "not an address at all"},
                 "OIDC_ISSUER in the environment isn't one Sanguity takes", "OIDC_ISSUER"),
                ("an issuer file holding one", {"OIDC_ISSUER_FILE": holding("bad-issuer", "plain.example.test, not an address\n")},
                 "OIDC_ISSUER in OIDC_ISSUER_FILE isn't one Sanguity takes", "OIDC_ISSUER_FILE"),
                ("an empty issuer file", {"OIDC_ISSUER_FILE": holding("empty-issuer", "\n")},
                 "OIDC_ISSUER_FILE names", "OIDC_ISSUER_FILE")):
            env = {**on, **env}
            with self.subTest(what), mock.patch.dict(os.environ, env):
                got, log = password()
                self.assertEqual(got, 403, "OIDC only stays on")
                self.assertIn(says, log)
                self.assertNotIn("plain.example.test", log, "never the value")
                page = client().get("/api/login/oidc").json()
                self.assertTrue(page.get("only"), page)
                self.assertIn(var, page.get("off", ""))
                self.assertNotIn(where, json.dumps(page))
        base = {"OIDC_ISSUER": self.idp.issuer, "OIDC_CLIENT_ID": "sanguity-test", "OIDC_CLIENT_SECRET": SECRET}
        with mock.patch.dict(os.environ, {**base, "OIDC_ONLY_FILE": holding("empty-only", "")}):
            got, log = password()
            self.assertEqual(got, 403, "an empty OIDC_ONLY_FILE keeps OIDC only on")
            self.assertIn("Sign in with OIDC only stays on", log)

    def test_lone_surrogate_in_return_error_or_code_is_refused(self):   # #1569
        """A lone UTF-16 surrogate in error or code on /api/login/oidc/return with a live state + browser cookie
        is refused with 401 (never echoed into JSONResponse.render as a 500)."""
        self.set_up()

        def post_raw(c, payload):
            return c.post("/api/login/oidc/return", content=json.dumps(payload).encode("ascii"),
                          headers={**H, "Content-Type": "application/json"})

        for payload in ({"error": "\ud800"}, {"error": "err_\ud800"}, {"code": "\ud800"}):
            c, url = self.start()
            r = post_raw(c, {"state": q(url)["state"], **payload})
            self.assertEqual(r.status_code, 401, f"{payload!r}: {r.text}")
            self.assertIn("detail", r.json())
        r = post_raw(client(), {"state": "\ud800", "code": "\ud800"})
        self.assertEqual(r.status_code, 401, r.text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
