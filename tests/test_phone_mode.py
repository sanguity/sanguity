#!/usr/bin/env python3
"""Phone mode (SANGUITY_PHONE=1, server/phone.py): the engine run inside the phone app, called in its own process.

- Mark: only a caller in the same process, which marks its ASGI scope, is answered, as the one built-in person. Without
  the mark every route and page is refused, whatever the method, path, header or cookie, under a URL base too; a
  websocket is closed, marked or not. The mark means nothing while phone mode is off.
- Routes: only a few answer (route_policy.PHONE), everything else is 404; a profile made is the person's own.
- Person: made once, no admin, freshly signed in for the routes the app may use alone; anything not as phone mode made it is a 500, never someone else.
- Start: refused beside demo mode, on a folder with other accounts or a server's own that has none yet, and as python -m
  server, before anything is written. One stopped part-way starts again, a journal SQLite left to finish included.
- The key is handed over, as the app does (tests/test_phone_key.py).
- What a start prints, and says as it stops, holds no path.
- Outside: every way out refuses before any lookup, and only the import worker runs.
- The log holds no path, address or header of a refused request.

Fictional data only.

  python3 tests/test_phone_mode.py
"""
import asyncio, atexit, contextlib, io, json, os, shutil, sqlite3, subprocess, sys, tempfile, threading, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-phone-test-")
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
TEMP = tempfile.tempdir = tempfile.mkdtemp(prefix="sanguity-phone-temp-")   # the app's temporary folder, this run's own: its start clears
atexit.register(shutil.rmtree, TEMP, ignore_errors=True)                      # what the last one left there, and /tmp is everybody's
os.environ["CONNECTED_SOURCES"] = "1"   # connected sources on, so their routes are here to be refused
KEY = b"k" * 32   # made up, handed over as the app does
FOLDERS = ("records", "keys", "backups", "watch-keys")


def data_env(tmp: str) -> dict[str, str]:
    """The environment that points the app at data folder tmp, in phone mode."""
    return dict(SANGUITY_DATA=tmp, SANGUITY_RECORDS=os.path.join(tmp, "records"), SANGUITY_BUILD=os.path.join(tmp, "no-build"),
                SANGUITY_WATCH_FILE=os.path.join(tmp, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(tmp, "www"),
                SANGUITY_BACKUPS=os.path.join(tmp, "backups"), SANGUITY_WATCH_KEYS=os.path.join(tmp, "watch-keys", "keys.json"),
                SANGUITY_KEY_FILE=os.path.join(tmp, "keys", "data_key"), SANGUITY_PHONE="1", SANGUITY_DEMO="",
                TMPDIR=TEMP, SANGUITY_SERVE_STATIC="1")   # the app has its pages, so their refusal is the mode's


os.environ.update(data_env(TMP))
for d in FOLDERS:
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from fastapi import HTTPException   # noqa: E402
from fastapi.testclient import TestClient   # noqa: E402
from starlette.requests import Request   # noqa: E402
from starlette.responses import StreamingResponse   # noqa: E402
from starlette.websockets import WebSocketDisconnect   # noqa: E402

from server import accounts, config, crypto, db as dbm, jobs, main, medications, net, once, phone, phone_backup, phone_damage, phone_more, phone_words, profiles, route_policy as rp, security as sec, settings, tracebacks, watch_store   # noqa: E402
import given   # noqa: E402  (a setting as the app holds it)

H = {"X-Sanguity": "1"}
client = TestClient(main.app, raise_server_exceptions=False)   # a caller without the mark
NOT_FOUND = {"detail": rp.NOT_FOUND_SAID}
own_name = phone_more.own_name


def setUpModule():
    crypto.keyring.hand_over([KEY])
    phone_more.own_name = lambda *_: None   # weakened: every test's person has the same name; the rule itself is TwoOfOneName's in tests/test_phone_more.py
    client.__enter__()   # the app's own start, in phone mode
    phone_words.pause()   # documents' words are read where a test asks for it (test_phone_words.py)


def tearDownModule():
    client.__exit__(None, None, None)


class Answer:
    def __init__(self, status, headers, body):
        self.status_code, self.headers, self.body = status, headers, body

    def json(self):
        return json.loads(self.body)


class Inside:
    """A caller in the app's own process, as the phone app's: ASGI, with the mark in the scope."""
    def __init__(self, app, mark="phone"):
        self.app, self.mark = app, mark

    def __call__(self, method, path, body=None, headers=None):
        path, _, query = path.partition("?")
        sent, data = [], b"" if body is None else body if isinstance(body, bytes) else json.dumps(body).encode()
        heads = {"host": "localhost", "x-sanguity": "1", "content-type": "application/json",
                 "content-length": str(len(data)), **(headers or {})}
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "scheme": "http", "method": method,
                 "path": path, "raw_path": path.encode(), "root_path": "", "query_string": query.encode(), "client": None,
                 "server": None, "headers": [(k.lower().encode(), v.encode()) for k, v in heads.items()],
                 rp.LISTENER: self.mark}
        parts = [{"type": "http.request", "body": data, "more_body": False}]

        async def receive():
            return parts.pop(0) if parts else {"type": "http.disconnect"}

        async def send(message):
            sent.append(message)
        try:
            asyncio.run(self.app(scope, receive, send))
        except Exception:   # an error in the app is raised to its caller once the 500 is sent, as to any ASGI server
            if not sent:
                raise
        return Answer(sent[0]["status"], {k.decode(): v.decode() for k, v in sent[0]["headers"]},
                      b"".join(m.get("body", b"") for m in sent[1:]))


inside = Inside(main.app)


@contextlib.contextmanager
def database():
    db = dbm.connect()
    try:
        yield db
    finally:
        db.close()


def person_id():
    with database() as db:
        return int(dbm.meta_get(db, phone.PERSON_META))


class Mark(unittest.TestCase):
    def test_marked_caller_is_the_built_in_person(self):
        me = inside("GET", "/api/me").json()
        self.assertEqual(me["user"]["username"], "phone")
        self.assertFalse(me["user"]["is_admin"])
        self.assertTrue(me["may_create_profiles"])

    def test_without_the_mark_every_route_is_refused(self):
        for method, path in rp.api_pairs(main.app):
            r = client.request(method, path.replace("{pid}", "1"), headers=H)
            self.assertEqual(r.status_code, 404, (method, path))
        self.assertEqual(client.get("/").status_code, 404)

    def test_without_the_mark_no_page_file_or_other_method(self):
        for path in ("/index.html", "/setup.html", "/login.html", "/css/app.css", "/js/app.js", "/js/", "/sw.js",
                     "/manifest.webmanifest", "/connect/return", "/api", "/api/", "/api/none", "//api/me"):
            self.assertEqual(client.get(path).status_code, 404, path)
        for method in ("HEAD", "OPTIONS", "PUT", "TRACE", "MADEUP"):
            for path in ("/api/me", "/api/profiles", "/css/app.css"):
                self.assertEqual(client.request(method, path, headers=H).status_code, 404, (method, path))

    def test_a_header_cannot_set_the_mark(self):
        self.assertEqual(client.get("/api/me", headers={**H, "sanguity.listener": "phone"}).status_code, 404)

    def test_no_host_or_url_base_gets_round_it(self):
        for host in ("localhost", "x/api/me?", "x/index.html#"):
            self.assertEqual(client.get("/api/me", headers={**H, "Host": host}).status_code, 404, host)
        with mock.patch.object(config, "url_base", lambda: "/sanguity"):   # weakened: a base in force, a restart setting
            for path in ("/sanguity/api/me", "/sanguity", "/sanguity/css/app.css", "/api/me"):
                self.assertEqual(client.get(path, headers=H).status_code, 404, path)
            self.assertEqual(inside("GET", "/sanguity/api/me").status_code, 200)

    def test_the_mark_means_nothing_outside_phone_mode(self):
        with mock.patch.object(config, "PHONE", False):   # weakened: config.PHONE is the switch under test, read at call time
            self.assertEqual(inside("GET", "/api/me").status_code, 404)
            self.assertEqual(inside("POST", "/api/profiles", {"name": "Ben"}).status_code, 404)
            self.assertEqual(client.get("/api/me").status_code, 401)   # the normal app, as before

    def test_no_websocket(self):   # marked or not; refused before any route or folder sees it
        async def marked(scope, receive, send):
            await main.app({**scope, rp.LISTENER: "phone"} if scope["type"] == "websocket" else scope, receive, send)
        for app in (main.app, marked):
            for path in ("/api/me", "/css/app.css", "/"):
                with self.assertRaises(WebSocketDisconnect) as closed, TestClient(app).websocket_connect(path):
                    pass
                self.assertEqual(closed.exception.code, 1008, path)

    def test_no_other_kind_of_scope(self):
        async def never(*_):
            raise AssertionError("answered")
        self.assertIsNone(asyncio.run(main.app({"type": "webtransport", "path": "/api/me", rp.LISTENER: "phone"}, never, never)))

    def test_mode_of(self):
        self.assertEqual(rp.mode_of({rp.LISTENER: "phone"}), "phone")
        self.assertEqual(rp.mode_of({}), "phone-unmarked")
        self.assertEqual(rp.mode_of({"headers": [(b"sanguity.listener", b"phone")]}), "phone-unmarked")
        self.assertEqual(rp.mode_of({rp.LISTENER: "sharing"}), "sharing")   # a mark wins
        self.assertNotIn("phone-unmarked", rp.MODES)
        with mock.patch.object(config, "PHONE", False):   # weakened: config.PHONE is the switch under test, read at call time
            self.assertNotIn(rp.mode_of({rp.LISTENER: "phone"}), rp.MODES)
            self.assertIsNotNone(rp.mode_of({rp.LISTENER: "phone"}))
            self.assertIsNone(rp.mode_of({}))


class Routes(unittest.TestCase):
    def test_only_these_answer(self):
        self.assertEqual({k for k, v in rp.PHONE.items() if v is rp.ALLOW},
                         {("GET", "/api/me"), ("POST", "/api/profiles"), ("GET", "/api/phone/backup"),
                          ("POST", "/api/phone/backup"), ("POST", "/api/phone/backup/done"), ("GET", "/api/phone/backup/password"),
                          ("POST", "/api/phone/backup/password"), ("DELETE", "/api/phone/backup/password"), ("GET", "/api/phone/reminders"),
                          ("GET", "/api/profiles/{pid}/phone/medications"), ("GET", "/api/profiles/{pid}/phone/medications/{key}"),
                          ("POST", "/api/profiles/{pid}/phone/medications/{key}/taking"), ("DELETE", "/api/profiles/{pid}/phone/medications/taking/{which}"),
                          ("POST", "/api/profiles/{pid}/phone/doses"), ("DELETE", "/api/profiles/{pid}/phone/doses/{did}"),
                          *((m, "/api/profiles/{pid}/phone/medications/{key}/schedule") for m in ("GET", "POST")),
                          *((m, "/api/profiles/{pid}/phone/medications/{key}/schedule/{rid}") for m in ("PUT", "PATCH", "DELETE")),
                          ("POST", "/api/profiles/{pid}/medications/own"),
                          *((m, "/api/profiles/{pid}/medications/own/{eid}") for m in ("PUT", "DELETE")),
                          *((m, "/api/profiles/{pid}/phone/type") for m in ("GET", "POST")),
                          ("GET", "/api/profiles/{pid}/phone/timeline"), ("GET", "/api/profiles/{pid}/phone/records/{event}"),
                          ("POST", "/api/profiles/{pid}/edits"), ("DELETE", "/api/profiles/{pid}/edits/{edit_id}"),
                          ("POST", "/api/profiles/{pid}/same"), ("DELETE", "/api/profiles/{pid}/same/{rid}"),
                          ("GET", "/api/profiles/{pid}/phone/labs"), ("GET", "/api/profiles/{pid}/phone/labs/{key}"),
                          ("PUT", "/api/profiles/{pid}/latest/seen"),
                          ("GET", "/api/profiles/{pid}/phone/overview"), ("PUT", "/api/profiles/{pid}/news/seen"),
                          ("GET", "/api/profiles/{pid}/phone/documents"), ("GET", "/api/profiles/{pid}/phone/documents/{doc}"),
                          ("GET", "/api/profiles/{pid}/phone/documents/{doc}/pages"), ("GET", "/api/profiles/{pid}/phone/documents/{doc}/pages/{n}"),
                          *(("POST", "/api/profiles/{pid}/phone/documents/{doc}/copy" + end) for end in ("", "/done")),
                          ("POST", "/api/profiles/{pid}/phone/add"), ("POST", "/api/phone/reading/stop"), ("GET", "/api/uploads/limits"),
                          ("POST", "/api/profiles/{pid}/phone/scan"), ("POST", "/api/phone/scan/done"), ("GET", "/api/profiles/{pid}/phone/words"),
                          ("GET", "/api/profiles/{pid}/jobs"), ("GET", "/api/profiles/{pid}/jobs/{jid}"),
                          ("POST", "/api/profiles/{pid}/jobs/{jid}/discard"), ("GET", "/api/profiles/{pid}/imports"),
                          ("POST", "/api/profiles/{pid}/imports/{iid}/undo"),
                          ("GET", "/api/profiles/{pid}/phone/changes"), ("GET", "/api/profiles/{pid}/phone/also"),
                          ("GET", "/api/profiles/{pid}/phone/profile"), ("PUT", "/api/profiles/{pid}/phone/profile"),
                          ("DELETE", "/api/profiles/{pid}"),
                          ("POST", "/api/profiles/{pid}/phone/export"), ("DELETE", "/api/profiles/{pid}/phone/export"),
                          ("GET", "/api/profiles/{pid}/jobs/{jid}/review"), ("POST", "/api/profiles/{pid}/jobs/{jid}/review"),
                          ("POST", "/api/profiles/{pid}/jobs/{jid}/add"), ("POST", "/api/profiles/{pid}/jobs/{jid}/keep")})
        for pair in rp.api_pairs(main.app) - set(rp.PHONE):
            self.assertIs(rp.verdict("phone", *pair), rp.HIDDEN, pair)

    def test_every_entry_is_a_real_route(self):
        self.assertEqual(rp.unclassified("phone", main.app)[1], set())

    def test_a_marked_caller_gets_nothing_else(self):
        for method, path in rp.api_pairs(main.app) - set(rp.PHONE):
            r = inside(method, path.replace("{pid}", "1"), {})
            self.assertEqual(r.status_code, 404, (method, path))
        for method, path in (("GET", "/"), ("GET", "/index.html"), ("GET", "/css/app.css"), ("HEAD", "/api/me"),
                             ("OPTIONS", "/api/me"), ("GET", "/api/profiles"), ("GET", "//api/me")):
            self.assertEqual(inside(method, path).status_code, 404, (method, path))
        self.assertEqual(inside("GET", "/api/healthz").json(), NOT_FOUND)

    def test_a_write_still_needs_the_apps_header(self):
        self.assertEqual(inside("POST", "/api/profiles", {"name": "Ben"}, {"x-sanguity": ""}).status_code, 403)

    def test_json_the_app_cant_keep(self):
        """NaN, a number too big to be read and levels without end: a 400 wherever a body goes, and nothing of it kept."""
        pid = inside("POST", "/api/profiles", {"name": "Rosalind Fictional"}).json()["id"]
        at = f"/api/profiles/{pid}"
        paths = (("POST", f"{at}/edits"), ("POST", f"{at}/same"), ("PUT", f"{at}/news/seen"), ("PUT", f"{at}/latest/seen"), ("POST", f"{at}/phone/doses"), ("POST", f"{at}/phone/add"), ("POST", f"{at}/jobs/1/review"), ("POST", f"{at}/jobs/1/add"), ("POST", f"{at}/phone/type"),
                 ("POST", f"{at}/phone/medications/m1/taking"), ("POST", f"{at}/phone/medications/m1/schedule"), ("PUT", f"{at}/phone/medications/m1/schedule/1"),
                 ("PATCH", f"{at}/phone/medications/m1/schedule/1"), ("POST", f"{at}/medications/own"), ("PUT", f"{at}/medications/own/1"), ("POST", "/api/profiles"))
        bad = (b"NaN", b"-Infinity", b"1e400", b"-1e400", b"9" * 5000, b"[" * 40 + b"]" * 40, b"[" * 100_000, b'{"x":' * 200 + b"1" + b"}" * 200)
        for method, path in paths:
            for value in bad:
                for body in (value, b'{"name": "x", "patch": {"value": %s}}' % value):
                    with self.subTest(path=path, body=body[:60]):
                        r = inside(method, path, body)
                        self.assertEqual((r.status_code, r.json()), (400, {"detail": "That can't be read."}))
        for method, path in (("POST", f"{at}/edits"), ("PUT", f"{at}/latest/seen")):
            self.assertEqual(inside(method, path, b"[1e400]", {"content-type": "application/vnd.x+json; charset=utf-8"}).status_code, 400)

    def test_other_bodies_go_to_their_route(self):
        """One that isn't JSON is the route's to refuse, as ever; one with the most an app sends goes through."""
        self.assertEqual(inside("POST", "/api/profiles", b"{").status_code, 422)
        self.assertEqual(inside("POST", "/api/profiles", b"").status_code, 422)
        self.assertEqual(inside("POST", "/api/profiles", b"NaN", {"content-type": "text/plain"}).status_code, 422)
        self.assertEqual(inside("POST", "/api/profiles", {"name": "Rosalind Fictional", "x": [1, -2.5, 1e300, {"y": [None, True]}]}).status_code, 200)

    def test_a_profile_made_is_the_persons_own(self):
        pid = inside("POST", "/api/profiles", {"name": "Ben"}).json()["id"]
        self.assertIn(("Ben", pid), [(p["name"], p["id"]) for p in inside("GET", "/api/me").json()["profiles"]])
        with database() as db:
            self.assertEqual([tuple(r) for r in db.execute("SELECT user_id, role FROM memberships WHERE profile_id=?", (pid,))],
                             [(person_id(), "owner")])


class Person(unittest.TestCase):
    def test_a_fresh_sign_in_is_the_persons_where_the_mode_lets_them(self):
        """What asks for one goes on for a route phone mode opens, asked from inside the app; nothing else does."""
        with database() as db:
            s = phone.session(db)

        def asks(**scope):
            try:
                main.fresh(Request({"type": "http", "method": "DELETE", "path": "/api/profiles/1", "headers": [], "client": None, **scope}), s, "delete a profile")
            except HTTPException as e:
                return e.status_code, e.detail
        inside_, no = {rp.LISTENER: rp.PHONE_MODE}, (403, "reauth_required")
        self.assertIsNone(asks(**inside_, **{"sanguity.verdict": rp.ALLOW}))
        for v in (rp.HIDDEN, rp.READ_ONLY, rp.PREVIEW, None):
            self.assertEqual(asks(**inside_, **{"sanguity.verdict": v}), no, v)
        self.assertEqual(asks(**inside_), no, "a route nobody asked the mode about")
        self.assertEqual(asks(**{"sanguity.verdict": rp.ALLOW}), no, "a request with no mark")
        self.assertEqual(asks(**{rp.LISTENER: rp.SHARING_MODE, "sanguity.verdict": rp.ALLOW}), no)
        with mock.patch.object(config, "PHONE", False):   # weakened: config.PHONE is the switch under test, read at call time
            self.assertEqual(asks(**inside_, **{"sanguity.verdict": rp.ALLOW}), no, "outside phone mode")

    def test_no_time_checked_and_no_row(self):
        with database() as db:
            s = phone.session(db)
            self.assertIsNone(s["verified_at"])
            self.assertEqual((s["sid"], s["username"], s["is_admin"]), (0, "phone", 0))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)

    def test_a_cookie_is_never_read(self):   # a real sign-in's, with and without the mark
        with database() as db:
            uid = accounts.create(db, "olive", password="maple tunnel brisk saddle")[0]   # fictional
            self.addCleanup(self.forget, uid)
            now = dbm.now()
            db.execute("INSERT INTO sessions(token_hash, user_id, created, last_seen, expires) VALUES(?, ?, ?, ?, ?)",
                       (sec.token_hash("a-token"), uid, now, now, now + 600))
            cookie = "; ".join(f"{n}=a-token" for n in config.session_cookies())
            scope = {"type": "http", "method": "GET", "path": "/api/me", "scheme": "http", "query_string": b"",
                     "headers": [(b"cookie", cookie.encode())]}
            self.assertIsNone(main._session(Request(scope), db))
            self.assertEqual(main._session(Request({**scope, rp.LISTENER: "phone"}), db)["username"], "phone")
            with mock.patch.object(config, "PHONE", False):   # weakened: config.PHONE is the switch under test, read at call time
                self.assertEqual(main._session(Request(scope), db)["username"], "olive")   # the cookie is a good one
                self.assertIsNone(main._session(Request({**scope, rp.LISTENER: "phone"}), db))
        self.assertEqual(inside("GET", "/api/me", headers={"cookie": cookie}).json()["user"]["username"], "phone")
        self.assertEqual(client.get("/api/me", headers={"cookie": cookie}).status_code, 404)

    def forget(self, uid):
        with database() as db:
            db.execute("DELETE FROM users WHERE id=?", (uid,))

    def test_access_is_asked_again_as_a_change_is_saved(self):   # with no session row to find, the person is asked for
        pid, uid = inside("POST", "/api/profiles", {"name": "Ben"}).json()["id"], person_id()
        with database() as db:
            main.need(db, phone.session(db), pid, "editor")
            with dbm.transaction(db):
                db.execute("UPDATE profiles SET name='Ben B' WHERE id=?", (pid,))
        with database() as db:
            self.assertEqual(db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()[0], "Ben B")
        for s in ({"id": uid + 1, "sid": 0}, {"id": uid, "sid": 7}):   # no one else's, and no session but the made-up one
            with database() as db, self.assertRaises(HTTPException) as e:
                main._session_still(db, s["id"], s["sid"])
            self.assertEqual(e.exception.status_code, 401)

    def test_nothing_is_saved_once_the_person_is_not_as_made(self):
        pid, uid = inside("POST", "/api/profiles", {"name": "Ben"}).json()["id"], person_id()
        with database() as other, database() as db, mock.patch.object(phone.log, "error"):   # weakened: only its log line kept off the output
            main.need(db, phone.session(db), pid, "editor")
            other.execute("UPDATE users SET disabled=1 WHERE id=?", (uid,))
            try:
                with self.assertRaises(phone.PhoneBroken), dbm.transaction(db):
                    db.execute("UPDATE profiles SET name='changed' WHERE id=?", (pid,))
                self.assertEqual(other.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()[0], "Ben")
            finally:
                other.execute("UPDATE users SET disabled=0 WHERE id=?", (uid,))

    def test_whats_saved_is_on_the_drive(self):   # not only in its cache, where an iPhone's plain sync stops
        asks = ("fullfsync", "checkpoint_fullfsync")
        with database() as db, phone._opened("rw") as other:
            self.assertEqual([x.execute(f"PRAGMA {p}").fetchone()[0] for x in (db, other) for p in asks], [1] * 4)
        with mock.patch.object(config, "PHONE", False), database() as db:   # weakened: a server
            self.assertEqual([db.execute(f"PRAGMA {p}").fetchone()[0] for p in asks], [0, 0])

    def test_session_only_in_phone_mode(self):
        with (database() as db,
              mock.patch.object(config, "PHONE", False),   # weakened: config.PHONE is the switch under test, read at call time
              mock.patch.object(phone.log, "error"),   # weakened: only its log line kept off the output
              self.assertRaises(phone.PhoneBroken)):
            phone.session(db)

    def test_a_person_not_as_made_is_a_500(self):   # never signed-out, never someone else
        uid = person_id()
        for do, undo in (("UPDATE users SET is_admin=1 WHERE id=?", "UPDATE users SET is_admin=0 WHERE id=?"),
                         ("UPDATE users SET disabled=1 WHERE id=?", "UPDATE users SET disabled=0 WHERE id=?"),
                         ("DELETE FROM meta WHERE k='phone_person' AND v=?", "INSERT INTO meta(k, v) VALUES('phone_person', ?)")):
            with database() as db:
                db.execute(do, (str(uid),))
                try:
                    with mock.patch.object(phone.log, "error") as said:
                        self.assertEqual(inside("GET", "/api/me").status_code, 500, do)
                    said.assert_called_once()
                finally:
                    db.execute(undo, (str(uid),))
        self.assertEqual(inside("GET", "/api/me").status_code, 200)


def in_folder(prefix):
    tmp = tempfile.mkdtemp(prefix=prefix)
    for d in FOLDERS:
        os.makedirs(os.path.join(tmp, d))
    return tmp


def start_app(tmp, env=None, key=KEY):
    """The app's start-up (main.lifespan) in a process of its own on data folder tmp, key handed over in phone mode."""
    script = (f"import asyncio, sys; sys.path.insert(0, {ROOT!r})\nfrom server import config, crypto, main\n"
              f"if config.PHONE and {key!r}:\n    crypto.keyring.hand_over([{key!r}])\n"
              "async def go():\n    async with main.lifespan(main.app):\n        print('STARTED', flush=True)\n"
              "asyncio.run(go())\n")
    return subprocess.run([sys.executable, "-c", script], env={**os.environ, **data_env(tmp), **(env or {})},
                          capture_output=True, text=True, timeout=120)


def rows(tmp, sql):
    db = sqlite3.connect(os.path.join(tmp, "sanguity.db"))
    try:
        return db.execute(sql).fetchall()
    finally:
        db.close()


def files(tmp):
    """Every folder under tmp, and every file with its bytes, but SQLite's own shared-memory and empty log (reading makes
    them)."""
    out = {}
    for top, folders, names in os.walk(tmp):
        out.update({os.path.relpath(os.path.join(top, d), tmp) + os.sep: None for d in folders})
        for n in names:
            with open(os.path.join(top, n), "rb") as f:
                body = f.read()
            if not n.endswith("-shm") and not (n.endswith("-wal") and not body):
                out[os.path.relpath(os.path.join(top, n), tmp)] = body
    return out


def leave_journal(tmp, sql=()):
    """The database of tmp as a process killed in the middle of a write leaves it: sql and more written into the file,
    the journal that undoes them beside it. Copied while a transaction whose pages didn't fit in memory is open."""
    work = tempfile.mkdtemp(prefix="sanguity-phone-journal-")
    path = os.path.join(work, "sanguity.db")
    if os.path.exists(os.path.join(tmp, "sanguity.db")):
        shutil.copy(os.path.join(tmp, "sanguity.db"), path)
    db = sqlite3.connect(path, isolation_level=None)
    db.execute("PRAGMA journal_mode=DELETE")
    db.execute("PRAGMA cache_size=1")
    db.execute("BEGIN IMMEDIATE")
    for s in sql:
        db.execute(s)
    db.execute("CREATE TABLE unfinished(x)")
    db.executemany("INSERT INTO unfinished VALUES(?)", [("x" * 3000,)] * 50)
    for name in ("sanguity.db", "sanguity.db-journal"):
        shutil.copy(os.path.join(work, name), os.path.join(tmp, name))
        assert os.path.getsize(os.path.join(tmp, name))
    db.close()


class Start(unittest.TestCase):   # each in a process of its own, with a data folder of its own
    def test_second_start_keeps_the_same_person_and_makes_no_setup_code(self):
        tmp, seen = in_folder("sanguity-phone-start-"), []
        for _ in range(2):
            r = start_app(tmp)
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            self.assertIn("STARTED", r.stdout)
            self.assertNotIn("Setup code", r.stdout)
            seen.append((rows(tmp, "SELECT id, username, is_admin, disabled, must_change_pw, pw_hash FROM users"),
                         rows(tmp, "SELECT v FROM meta WHERE k='phone_person'")))
        self.assertEqual(seen[0], seen[1])
        (uid, *who, _), = seen[0][0]
        self.assertEqual((who, seen[0][1]), (["phone", 0, 0, 0], [(str(uid),)]))
        self.assertEqual(rows(tmp, "SELECT 1 FROM meta WHERE k='setup_code'"), [])
        self.assertFalse(os.path.exists(os.path.join(tmp, os.path.basename(config.SETUP_CODE_FILE))))

    def test_a_first_start_stopped_part_way_starts_again(self):   # the file made, no table in it yet
        tmp = in_folder("sanguity-phone-half-")
        sqlite3.connect(os.path.join(tmp, "sanguity.db")).close()
        r = start_app(tmp)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertEqual(rows(tmp, "SELECT username FROM users"), [("phone",)])

    def test_a_journal_left_by_a_stop_is_finished_by_the_next_start(self):   # only a connection that may write can
        tmp = in_folder("sanguity-phone-journal-")
        leave_journal(tmp)
        r = start_app(tmp)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertEqual(rows(tmp, "SELECT username FROM users"), [("phone",)])
        self.assertEqual(rows(tmp, "SELECT 1 FROM sqlite_master WHERE name='unfinished'"), [])

    def test_a_journal_left_on_someone_elses_data_is_undone_and_refused(self):
        tmp = in_folder("sanguity-phone-journal-other-")
        db = sqlite3.connect(os.path.join(tmp, "sanguity.db"), isolation_level=None)
        db.executescript(dbm.SCHEMA[0])
        db.execute("INSERT INTO users(username, pw_hash, created) VALUES('olive', 'x', 0)")
        db.close()
        before = files(tmp)
        leave_journal(tmp, ["DELETE FROM users"])
        r = start_app(tmp)
        self.assertEqual(r.returncode, 1, r.stderr[-2000:])
        self.assertIn(phone.NOT_OWN_SAID, r.stderr)
        self.assertEqual(files(tmp), before)   # as it was before the write that was stopped, and no more

    def test_a_clean_up_that_fails_stops_a_server_but_not_a_phone(self):
        names = ("prof.sweep_imported", "cycle_tracking.restored", "uploads.cleanup", "export.strip_all", "cycle_tracking.strip_old",
                 "jobs.recover", "jobs.sweep_waiting", "journal_photos.sweep_all", "insurance.sweep_all", "prof.sweep",
                 "cycle_tracking.forget_done", "uploads.orphaned", "uploads.sweep_plain")
        script = (f"import asyncio, io, json, logging, sys; sys.path.insert(0, {ROOT!r})\nfrom unittest import mock\n"
                  "from server import config, crypto, cycle_tracking, export, insurance, jobs, journal_photos, main, profiles as prof, uploads\n"
                  f"if config.PHONE:\n    crypto.keyring.hand_over([{KEY!r}])\n"
                  "async def go():\n    async with main.lifespan(main.app):\n        pass\n"
                  f"out, names = {{}}, {names!r}\n"
                  "for name in names:\n    for error in (OSError(5, 'no', '/a/made-up/path'), SystemExit('stop')):\n"
                  "        heard, (module, do) = io.StringIO(), name.split('.')\n"
                  "        handler = logging.StreamHandler(heard)\n        logging.getLogger('sanguity').addHandler(handler)\n"
                  "        try:\n            with mock.patch.object(globals()[module], do, side_effect=error):\n                asyncio.run(go())\n"
                  "            stopped = None\n        except BaseException as e:\n            stopped = type(e).__name__\n"
                  "        logging.getLogger('sanguity').removeHandler(handler)\n"
                  "        out.setdefault(name, []).append((stopped, heard.getvalue()))\nprint('SAID ' + json.dumps(out))\n")

        def said(tmp, env):
            r = subprocess.run([sys.executable, "-c", script], env={**os.environ, **data_env(tmp), **env}, capture_output=True, text=True, timeout=120)
            lines = [line for line in r.stdout.splitlines() if line.startswith("SAID ")]
            self.assertTrue(lines, r.stderr[-2000:])
            return json.loads(lines[0][5:])
        for name, (failed, stopped) in said(in_folder("sanguity-phone-clears-"), {}).items():
            self.assertEqual(failed, [None, "a clean-up at the start failed: OSError\n"], name)
            self.assertEqual(stopped[0], "SystemExit", name)
        for name, (failed, stopped) in said(in_folder("sanguity-server-clears-"), {"SANGUITY_PHONE": ""}).items():
            self.assertEqual(failed[0], None if name == "jobs.sweep_waiting" else "OSError", name)   # that one has never stopped a start
            self.assertNotIn("clean-up", failed[1], name)
            self.assertEqual(stopped[0], "SystemExit", name)

    STEPS = """profiles.check_folders phone.follow_folder settings_import.take atrest.seal_everything records.backfill_key_hashes records.rekey_stamped
        records.merge_copies medications.rekey_old labmap.scope_old sync.backfill_keys profiles.migrate_files records.backfill_edges settings.migrate_files
        watch_store.migrate settings.keep_sources_on settings.keep_record_names doccat.move_keydocs profiles.bootstrap watch_keys.publish
        edits.migrate_corrections milestones.migrate profiles.sync_build backup_jobs.recover updater.at_start offsite_jobs.recover ocr.recover
        accounts.end_lost_access server_settings.log_start""".split()
    # what deletes by what the database says
    CLEARS = """records.merge_copies profiles.migrate_files profiles.sweep_imported settings.migrate_files watch_store.migrate cycle_tracking.restored
        cycle_tracking.forget_done uploads.cleanup export.strip_all cycle_tracking.strip_old jobs.sweep_waiting journal_photos.sweep_all insurance.sweep_all
        accounts.end_lost_access""".split()

    def started_with(self, tmp, do, names):
        """do(name, start), in Python, for each of names in one process that starts the app on tmp: what it gives, by name."""
        script = (f"import asyncio, importlib, io, json, logging, sys; sys.path.insert(0, {ROOT!r})\nfrom unittest import mock\n"
                  "from server import crypto, main, phone\n"
                  f"crypto.keyring.hand_over([{KEY!r}])\n"
                  "async def go():\n    async with main.lifespan(main.app):\n        pass\n"
                  "def at(name):\n    module, do = name.split('.')\n    return importlib.import_module('server.' + module), do\n"
                  "def start():\n    heard = io.StringIO()\n    handler = logging.StreamHandler(heard)\n    logging.getLogger('sanguity').addHandler(handler)\n"
                  "    try:\n        asyncio.run(go())\n        return None, heard.getvalue()\n    except BaseException as e:\n        return type(e).__name__, heard.getvalue()\n"
                  "    finally:\n        logging.getLogger('sanguity').removeHandler(handler)\n"
                  f"{do}\nassert start() == (None, '')   # the person made\nprint('SAID ' + json.dumps({{name: do(name, start) for name in {names!r}}}))\n")
        r = subprocess.run([sys.executable, "-c", script], env={**os.environ, **data_env(tmp)}, capture_output=True, text=True, timeout=120)
        lines = [line for line in r.stdout.splitlines() if line.startswith("SAID ")]
        self.assertTrue(lines, r.stderr[-2000:])
        return json.loads(lines[0][5:])

    def test_a_step_that_damage_stops_is_passed_over(self):
        """Logged by its kind alone, and the app opens; from then on nothing is cleared. An error that isn't damage's stops the start."""
        do = ("def do(name, start):\n    out = []\n    for error in (ValueError('/a/made-up/path'), PermissionError(13, 'no', '/a/made-up/path')):\n"
              "        with mock.patch.object(*at(name), side_effect=error):\n            out.append((*start(), phone.may_clear()))\n    return out")
        for name, (damage, other) in self.started_with(in_folder("sanguity-phone-steps-"), do, self.STEPS).items():
            stopped, heard, clears = damage
            self.assertEqual((stopped, clears), (None, False), (name, heard))
            self.assertRegex(heard, r"\Aa step of the start was passed over: [^:/]*: ValueError\n", name)
            self.assertNotIn("made-up", heard, name)
            self.assertEqual(other[0], "PermissionError", name)

    def test_what_comes_before_and_between(self):
        """Its own steps: before the data folder is touched, and before anything goes by what the database says. A clean-up of them that fails is passed over."""
        do = ("def do(name, start):\n    called = []\n    import contextlib\n"
              "    def look_on(name):\n        module, does = at(name)\n        real = getattr(module, does)\n"
              "        def step(*args, **kwargs):\n            called.append(name)\n            return real(*args, **kwargs)\n        return mock.patch.object(module, does, step)\n"
              "    with contextlib.ExitStack() as stack:\n        for n in name.split():\n            stack.enter_context(look_on(n))\n        stopped = start()\n"
              "    out = [stopped, called]\n    for n in ('phone_damage.copies_left', 'phone_backup.start_begins'):\n"
              "        with mock.patch.object(*at(n), side_effect=OSError(5, 'no')):\n            out.append(start())\n    return out")
        names = ("phone.check_install phone.mend_indexes phone_damage.copies_left phone.copy_before_update phone_backup.start_begins atrest.keep_private "
                 "db.init profiles.check_folders atrest.load_pepper phone_damage.empty_log phone.follow_folder settings_import.take phone.on_start server_settings.log_start")
        got = self.started_with(in_folder("sanguity-phone-first-"), do, [names, "ready.begin ready.note main._setup_code updates.seen"])
        ours = got[names]
        self.assertEqual(ours[0], [None, ""])
        self.assertEqual([n for i, n in enumerate(ours[1]) if n not in ours[1][:i]], names.split())
        self.assertEqual(ours[2:], [[None, "a clean-up at the start failed: OSError\n"]] * 2)
        self.assertEqual(got["ready.begin ready.note main._setup_code updates.seen"][:2], [[None, ""], []], "a server's alone")

    def test_nothing_is_cleared_where_it_may_not_be(self):
        """By what a damaged database says: each of these waits, and the jobs a stop left are ended with none of their files removed."""
        do = ("def do(name, start):\n    out = {}\n    for may in (True, False):\n        called = []\n        module, does = at(name)\n        real = getattr(module, does)\n"
              "        def step(*args, **kwargs):\n            called.append(args[1:])\n            return real(*args, **kwargs)\n"
              "        with mock.patch.object(phone, 'may_clear', lambda: may), mock.patch.object(module, does, step):\n"
              "            stopped, heard = start()\n        out[str(may)] = [stopped, len(called), [x for a in called for x in a if isinstance(x, bool)]]\n    return out")
        got = self.started_with(in_folder("sanguity-phone-may-"), do, [*self.CLEARS, "jobs.recover", "watch_store.cut_short"])
        self.assertEqual(got.pop("jobs.recover"), {"True": [None, 1, [True]], "False": [None, 1, [False]]})
        self.assertEqual(got.pop("watch_store.cut_short"), {"True": [None, 0, []], "False": [None, 1, []]})
        do = ("def do(name, start):\n    with mock.patch.object(phone, 'may_clear', lambda: False), mock.patch.object(*at(name), side_effect=ValueError('no')):\n        return start()")
        self.assertEqual(self.started_with(in_folder("sanguity-phone-cut-"), do, ["watch_store.cut_short"]),
                         {"watch_store.cut_short": [None, "a step of the start was passed over: : ValueError\n"]})
        for name, asked in got.items():
            self.assertIsNone(asked["True"][0], name)
            self.assertGreaterEqual(asked["True"][1], 1, name)
            self.assertEqual(asked["False"][:2], [None, 0], name)

    def test_a_kill_with_writes_in_the_log_starts_again(self):   # what the last start wrote is still in the -wal
        tmp, script = in_folder("sanguity-phone-kill-"), (
            f"import asyncio, os, sys; sys.path.insert(0, {ROOT!r})\nfrom server import crypto, main\n"
            f"crypto.keyring.hand_over([{KEY!r}])\n"
            "async def go():\n    async with main.lifespan(main.app):\n        db = main.dbm.connect()\n"
            "        main.dbm.meta_set(db, 'last', '1')\n        os._exit(9)\nasyncio.run(go())\n")
        r = subprocess.run([sys.executable, "-c", script], env={**os.environ, **data_env(tmp)}, capture_output=True, timeout=120)
        self.assertEqual(r.returncode, 9)
        self.assertTrue(os.path.getsize(os.path.join(tmp, "sanguity.db-wal")))
        r = start_app(tmp)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertEqual(rows(tmp, "SELECT username FROM users"), [("phone",)])

    def test_refuses_a_servers_install_with_no_account_yet(self):   # else its setup code would go, and its owner's way in
        tmp = in_folder("sanguity-phone-setup-")
        self.assertEqual(start_app(tmp, {"SANGUITY_PHONE": ""}).returncode, 0)   # a server's own first start
        self.assertEqual(len(rows(tmp, "SELECT 1 FROM meta WHERE k='setup_code'")), 1)
        self.refused(tmp)
        db = sqlite3.connect(os.path.join(tmp, "sanguity.db"))   # no code waiting, but a profile nobody owns
        db.execute("DELETE FROM meta WHERE k='setup_code'")
        db.execute("INSERT INTO profiles(name, created) VALUES('Olive', 0)")
        db.commit()
        db.close()
        self.refused(tmp)

    def refused(self, tmp):
        before = files(tmp)
        r = start_app(tmp)
        self.assertEqual(r.returncode, 1, r.stderr[-2000:])
        self.assertIn(phone.NOT_OWN_SAID, r.stderr)
        self.assertEqual(files(tmp), before)

    def test_the_person_isnt_made_beside_a_setup_code_or_a_profile(self):   # on_start's own check, in its transaction
        for sql in ("INSERT INTO meta(k, v) VALUES('setup_code', 'x')", "INSERT INTO profiles(name, created) VALUES('Olive', 0)"):
            with contextlib.closing(sqlite3.connect(":memory:", isolation_level=None)) as db:
                db.row_factory = sqlite3.Row
                dbm.upgrade(db)
                db.execute(sql)
                with self.assertRaises(SystemExit) as stop:
                    phone.on_start(db)
                self.assertEqual(str(stop.exception), phone.NOT_OWN_SAID)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM users").fetchone()[0], 0)

    def test_a_start_prints_no_path(self):   # TZ set: a server's start says which file it took it into
        tmp = in_folder("sanguity-phone-prints-")
        for _ in range(2):
            r = start_app(tmp, {"TZ": "Europe/London"})
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            self.assertEqual(r.stdout, "STARTED\n")   # the test's own line, printed once it's up
            self.assertNotIn(tmp, r.stderr)
        r = start_app(tmp, key=None)   # a start that stops, whose words name the key file
        self.assertEqual(r.returncode, 1)
        self.assertIn("can't be read without the key", r.stderr)
        self.assertNotIn(tmp, r.stdout + r.stderr)

    def test_a_servers_start_prints_as_before(self):
        tmp = in_folder("sanguity-server-prints-")
        r = start_app(tmp, {"SANGUITY_PHONE": "", "TZ": "Europe/London"})
        self.assertIn(f"Made a new encryption key at {os.path.join(tmp, 'keys', 'data_key')}.", r.stdout)
        self.assertIn(f"[settings] taken from the environment into {os.path.join(tmp, 'server-settings.json')}, once: TZ.", r.stdout)
        self.assertIn("Setup code:", r.stdout)

    def test_only_the_starts_own_thread_is_quiet(self):   # the app around it may print meanwhile
        with contextlib.redirect_stdout(io.StringIO()) as out:
            with phone._quiet():
                print("the start's")
                t = threading.Thread(target=print, args=("the app's",))
                t.start()
                t.join()
            print("after")
        self.assertEqual(out.getvalue(), "the app's\nafter\n")

    def test_refuses_a_folder_that_has_other_accounts(self):
        tmp = in_folder("sanguity-phone-other-")
        self.assertEqual(start_app(tmp, {"SANGUITY_PHONE": ""}).returncode, 0)   # a server's own first start
        for name in ("olive", "phone"):   # one named as the person is still not it
            db = sqlite3.connect(os.path.join(tmp, "sanguity.db"))
            db.execute("DELETE FROM users")
            db.execute("INSERT INTO users(username, pw_hash, created) VALUES(?, 'x', 0)", (name,))
            db.commit()
            db.close()
            before = files(tmp)
            r = start_app(tmp)
            self.assertEqual(r.returncode, 1, r.stderr[-2000:])
            self.assertIn(phone.NOT_OWN_SAID, r.stderr)
            self.assertNotIn("STARTED", r.stdout)
            self.assertEqual(files(tmp), before)   # nothing written
            self.assertEqual(rows(tmp, "SELECT username FROM users"), [(name,)])

    def test_an_account_beside_the_person_stops_the_next_start(self):
        with database() as db:
            uid = accounts.create(db, "olive", password="maple tunnel brisk saddle")[0]   # fictional
            try:
                for check in (phone.check_install, lambda: phone.on_start(db)):   # before anything is written, and as it's made
                    with self.assertRaises(SystemExit) as stop:
                        check()
                    self.assertEqual(str(stop.exception), phone.NOT_OWN_SAID)
            finally:
                db.execute("DELETE FROM users WHERE id=?", (uid,))
            phone.check_install()

    def test_refuses_with_demo_mode(self):
        tmp = in_folder("sanguity-phone-demo-")
        before = files(tmp)
        r = start_app(tmp, {"SANGUITY_DEMO": "1", "FORWARDED_ALLOW_IPS": "172.18.0.2"})
        self.assertEqual(r.returncode, 1, r.stderr[-2000:])
        self.assertIn(phone.BOTH_SAID, r.stderr)
        self.assertEqual(files(tmp), before)

    def test_python_m_server_refuses(self):
        tmp = os.path.join(tempfile.mkdtemp(prefix="sanguity-phone-server-"), "data")
        r = subprocess.run([sys.executable, "-m", "server"], cwd=ROOT, capture_output=True, text=True, timeout=60,
                           env={**os.environ, **data_env(tmp), "HOST": "127.0.0.1", "PORT": "0"})
        self.assertEqual((r.returncode, r.stderr.strip()), (1, phone.SERVER_SAID))
        self.assertFalse(os.path.exists(tmp))

    def test_outside_phone_mode_nobody_is_made(self):
        with (database() as db,
              mock.patch.object(config, "PHONE", False),   # weakened: config.PHONE is the switch under test, read at call time
              mock.patch.object(accounts, "create", side_effect=AssertionError("made"))):   # weakened: proves no account is made
            phone.on_start(db)


def failing(kind=ValueError, code=None):
    """An error as something kept that's damaged, or SQLite, gives it."""
    e = kind("made up")
    if code is not None:
        e.sqlite_errorcode, e.sqlite_errorname = code, "SQLITE_MADE_UP"
    return e


NO_ROOM = OSError(28, "made up")


class Damaged(unittest.TestCase):
    """What's answered where something kept is damaged or the phone is full, and what's answered all the same."""

    def setUp(self):
        self.pid = inside("POST", "/api/profiles", {"name": "Robin Fairweather"}).json()["id"]

    def imports(self, e):
        with mock.patch("server.history.entries", side_effect=e), self.assertLogs("sanguity", "ERROR"):   # weakened: where the error comes from
            r = inside("GET", f"/api/profiles/{self.pid}/imports")
        return r.status_code, r.json()

    def test_a_full_phone(self):
        want = (507, {"detail": phone_backup.FULL_SAID})
        behind = failing()
        behind.__cause__ = NO_ROOM   # (what ended the request, with a full phone behind it)
        for e in (NO_ROOM, failing(sqlite3.OperationalError, sqlite3.SQLITE_FULL), behind):
            with self.subTest(type(e).__name__):
                self.assertEqual(self.imports(e), want)
        for kind in (sqlite3.OperationalError, sqlite3.DatabaseError):   # one that says something else for want of room
            with self.subTest(kind.__name__), mock.patch.object(phone_backup, "_no_room", lambda: True):   # weakened: a full disk
                self.assertEqual(self.imports(failing(kind, sqlite3.SQLITE_CORRUPT)), want)

    def test_a_full_phone_met_in_a_route(self):
        """Answered there already, as a server's are (guard would do it too): only what isn't one goes further."""
        self.assertIs(main.app.exception_handlers[OSError], main.full_phone)
        self.assertIs(main.app.exception_handlers[sqlite3.DatabaseError], main.full_phone)
        for handler, full, other in ((main.full_phone, NO_ROOM, PermissionError(13, "made up")),
                                     (main.read_only_database, failing(sqlite3.OperationalError, sqlite3.SQLITE_FULL), failing(sqlite3.OperationalError, sqlite3.SQLITE_ERROR))):
            with mock.patch.object(main.log, "error"):   # weakened: only its log line kept off the output
                r = asyncio.run(handler(None, full))
            self.assertEqual((r.status_code, json.loads(r.body)), (507, {"detail": phone_backup.FULL_SAID}))
            with self.assertRaises(type(other)) as e:
                asyncio.run(handler(None, other))
            self.assertIs(e.exception, other)

    def test_a_wait_that_took_too_long(self):
        with mock.patch("server.history.entries", side_effect=failing(sqlite3.OperationalError, sqlite3.SQLITE_BUSY)):   # weakened: where the error comes from
            r = inside("GET", f"/api/profiles/{self.pid}/imports")
        self.assertEqual((r.status_code, r.json()["busy"], r.headers["retry-after"]), (503, True, "2"))

    def test_damage_is_said_with_whose_it_is(self):
        with mock.patch.object(phone_damage, "is_damage", lambda *a: True):   # weakened: only taken for damage
            self.assertEqual(self.imports(failing()), (409, {"detail": phone_damage.SAID.format("Robin Fairweather"), "damaged": True}))
        with mock.patch("server.history.entries", side_effect=failing()):   # weakened: a bug, with nothing damaged
            self.assertEqual(inside("GET", f"/api/profiles/{self.pid}/imports").status_code, 500)

    def test_a_profile_whose_row_or_whose_access_is_lost(self):
        with database() as db:
            db.execute("DELETE FROM memberships WHERE profile_id=?", (self.pid,))
            self.assertEqual([main.role_of(db, person_id(), p) for p in (self.pid, 9999)], ["owner", None])
        self.assertEqual(inside("GET", f"/api/profiles/{self.pid}/imports").status_code, 200)
        self.assertEqual(inside("GET", "/api/profiles/9999/imports").status_code, 404)
        with contextlib.closing(sqlite3.connect(config.DB_PATH, isolation_level=None)) as db:
            db.execute("INSERT INTO memberships(profile_id, user_id, role) VALUES(9999, ?, 'owner')", (person_id(),))
            self.addCleanup(self.no_access, 9999)
        with self.assertLogs("sanguity", "ERROR"):
            r = inside("GET", "/api/profiles/9999/imports")
        self.assertEqual((r.status_code, r.json()), (409, {"detail": phone_damage.SOME_SAID, "damaged": True}))

    def no_access(self, pid):
        with database() as db:
            db.execute("DELETE FROM memberships WHERE profile_id=?", (pid,))

    def test_the_first_screen_goes_on_and_says_so(self):
        """Whatever beside the profiles can't be read has its default; "damaged" says it, and is null while all is well."""
        self.assertIsNone(inside("GET", "/api/me").json()["damaged"])
        for module, does in ((watch_store, "has"), (accounts, "has_second_factor"), (settings, "connected_sources")):
            with self.subTest(does), mock.patch.object(module, does, side_effect=failing()):   # weakened: a value that can't be read
                r = inside("GET", "/api/me")
                self.assertEqual((r.status_code, r.json()["damaged"]), (200, phone.TOLD_SAID))
                self.assertIn(self.pid, [p["id"] for p in r.json()["profiles"]])
        real = phone_damage.people
        with mock.patch.object(phone_damage, "people", lambda db: (real(db)[0], True)):   # weakened: a page of the table that can't be read
            self.assertEqual(inside("GET", "/api/me").json()["damaged"], phone.TOLD_SAID)
        with database() as db:
            class Torn:   # weakened: one table that's damaged
                def __getattr__(self, name):
                    return getattr(db, name)

                def execute(self, sql, *args):
                    if "FROM series" in sql:
                        raise failing(sqlite3.DatabaseError, sqlite3.SQLITE_CORRUPT)
                    return db.execute(sql, *args)
            met = []
            its, hurt = main._phones_profiles(Torn(), met.append)
            self.assertEqual(([p["empty"] for p in its if p["id"] == self.pid], hurt, bool(met)), ([["health"]], False, True))
            self.assertEqual(main._profiles_for(db, person_id()), main._phones_profiles(db)[0])

    def test_a_name_and_who_may_make_one(self):
        for name, said in (("", "Type a name."), ("x" * 81, "That name is too long. 80 characters at most.")):
            r = inside("POST", "/api/profiles", {"name": name})
            self.assertEqual((r.status_code, r.json()), (400, {"detail": said}))
        with mock.patch.object(settings, "install_value", lambda key: "admins"):   # weakened: a server's rule, which a backup could bring
            self.assertEqual(inside("POST", "/api/profiles", {"name": "Bo"}).status_code, 200)

    def test_a_profile_removed(self):
        """The copy of the database that still has it goes too, and what fails after the removal doesn't say that it failed."""
        copy = phone._copies()[0]
        for module, does, e, said in ((None, None, None, None), (main.watch_keys, "publish", failing(), None), (main.activity, "log", failing(), None),
                                      (phone_damage, "clear_copies", failing(), "copy"), (phone_damage, "clear_copies", NO_ROOM, "copy")):
            pid = inside("POST", "/api/profiles", {"name": "Bo"}).json()["id"]
            with open(copy, "wb") as f:
                f.write(b"a made-up copy")
            self.addCleanup(lambda: os.path.exists(copy) and os.remove(copy))
            with (self.subTest(does), mock.patch.object(phone_damage, "empty_log", wraps=phone_damage.empty_log) as emptied,   # weakened: only looked on
                  mock.patch.object(module, does, side_effect=e) if module else contextlib.nullcontext(), mock.patch.object(main.log, "error")):   # weakened: what follows the removal fails
                r = inside("DELETE", f"/api/profiles/{pid}", {"confirm_name": "Bo"})
                self.assertEqual(r.status_code, 200, r.body)
                self.assertEqual(r.json()["said"], said and phone_damage.COPY_SAID.format("Bo"))
                self.assertEqual(os.path.exists(copy), bool(said))
                emptied.assert_called_once()
            with database() as db:
                self.assertIsNone(db.execute("SELECT 1 FROM profiles WHERE id=?", (pid,)).fetchone())
        with database() as db:
            kept = [json.loads(crypto.dec(d)) for d, in db.execute("SELECT detail FROM activity WHERE action='profile.delete'")]
        self.assertTrue(kept)
        self.assertEqual([x for x in kept if "name" in x], [])   # its name goes with it


class Saved(unittest.TestCase):
    """A change that was saved is never answered as if it hadn't been."""

    def made_and_then(self, e):
        """What a profile made is answered where e follows its being saved; whether it's there."""
        real = profiles.create_profile

        def made(db, *args, **kwargs):
            def fails():
                raise e
            dbm.after_commit(db, fails)
            return real(db, *args, **kwargs)
        with database() as db:
            before = db.execute("SELECT COUNT(*) FROM profiles").fetchone()[0]
            with mock.patch.object(profiles, "create_profile", made), mock.patch.object(main.log, "error"):   # weakened: an error once it's saved
                r = inside("POST", "/api/profiles", {"name": "Bo"})
            self.assertEqual(db.execute("SELECT COUNT(*) FROM profiles").fetchone()[0], before + 1)
        return r.status_code, r.json()

    def test_an_error_after_it(self):
        self.assertEqual(self.made_and_then(failing()), (500, {"detail": once.MAYBE_SAID}))
        self.assertEqual(self.made_and_then(NO_ROOM), (500, {"detail": phone_backup.LOOK_SAID}))
        behind = failing()
        behind.__cause__ = NO_ROOM
        self.assertEqual(self.made_and_then(behind), (500, {"detail": phone_backup.LOOK_SAID}))

    def test_damage_met_after_it_is_no_bug(self):
        """It's answered, and nothing is raised for the log once that's sent; anything else is."""
        async def ask(request):
            raise failing()

        async def answered():
            dbm.saved.set([1])
            return await main._answered(ask, Request({"type": "http", "method": "POST", "path": "/api/profiles", "headers": []}))
        for its, raised in ((object(), False), (None, True)):
            with mock.patch.object(phone_damage, "answer", lambda *a: its):   # weakened: whether it's damage
                self.assertEqual(asyncio.run(answered()).background is not None, raised)

    def test_sent_again_by_the_one_person(self):
        given_ = []

        async def handled(request, call_next, token, access, still):
            given_.append(token)
            return await call_next(request)
        with mock.patch.object(once, "handle", handled):   # weakened: only what it's given is looked at
            inside("POST", "/api/profiles", {"name": "Bo"}, {"x-sanguity-once": "a-made-up-key", "cookie": "sg_session=x"})
        self.assertEqual(given_, [once.PHONE])


class Again(unittest.TestCase):
    """A create sent twice (once.py), where the first was saved and something then went wrong."""

    def setUp(self):
        once.forget()
        self.addCleanup(once.forget)

    def send(self, answers, still=lambda request, access: True, saved=(1,)):
        """What the same create sent twice is answered, or raises, each time; and how often its route was asked. saved: what each saved."""
        request, asked, out = Request({"type": "http", "method": "POST", "path": "/api/profiles", "headers": [(b"x-sanguity-once", b"a-made-up-key")]}), [], []

        async def route(_):
            asked.append(1)
            dbm.saved.get().extend(saved)
            does = answers[len(asked) - 1]
            if isinstance(does, BaseException):
                raise does
            r = StreamingResponse(iter([b"made %d" % len(asked)]), status_code=does)
            r.body = b"made %d" % len(asked)   # (as look()'s, a whole one, has it)
            return r

        async def one():
            dbm.saved.set([])
            return await once.handle(request, route, once.PHONE, lambda r: None, still)
        for _ in range(2):
            try:
                out.append(asyncio.run(one()))
            except (Exception, asyncio.CancelledError) as e:   # weakened: what's raised is what's compared
                out.append(e)
        return out, len(asked)

    def test_the_answer_there_was(self):
        for status, asked, repeat in ((201, 1, "1"), (500, 1, "1"), (200, 2, None), (409, 2, None)):
            with self.subTest(status):
                once.forget()
                (_, again), n = self.send([status, status])
                self.assertEqual((again.status_code, n, again.headers.get("x-sanguity-repeat")), (status, asked, repeat))
                if repeat:
                    self.assertEqual(again.body, b"made 1")

    def test_a_500_with_nothing_saved_is_tried_again(self):
        self.assertEqual(self.send([500, 201], saved=())[1], 2)

    def test_stopped_before_it_was_answered(self):
        """Once something was saved the same again is told to look; with nothing saved it's tried again."""
        for e in (asyncio.CancelledError(), failing()):
            with self.subTest(type(e).__name__):
                once.forget()
                (first, again), n = self.send([e, 201])
                self.assertIs(type(first), type(e))
                self.assertEqual((n, again.status_code, json.loads(again.body)), (1, 500, {"detail": once.MAYBE_SAID}))
                once.forget()
                (_, again), n = self.send([e, 201], saved=())
                self.assertEqual((n, again.status_code), (2, 201))

    def test_who_it_is_cant_be_asked_again(self):
        """It was made, so it isn't sent to its route; a bug is still raised for the log, a full phone isn't one."""
        for e, said, raised in ((failing(), once.MAYBE_SAID, True), (NO_ROOM, phone_backup.LOOK_SAID, False)):
            with self.subTest(type(e).__name__):
                once.forget()
                (_, again), n = self.send([201], still=mock.Mock(side_effect=e))
                self.assertEqual((n, again.status_code, json.loads(again.body)), (1, 500, {"detail": said}))
                self.assertEqual(again.background is not None, raised)
                if raised:
                    with self.assertRaises(type(e)) as got:
                        asyncio.run(again.background())
                    self.assertIs(got.exception, e)


class Kept(unittest.TestCase):
    """What's read of what the phone kept, where some of it is damaged; what's only passing keeps its error."""

    BUSY, TORN = (sqlite3.OperationalError, sqlite3.SQLITE_BUSY), (sqlite3.DatabaseError, sqlite3.SQLITE_CORRUPT)

    def setUp(self):
        self.pid = inside("POST", "/api/profiles", {"name": "Robin Fairweather"}).json()["id"]

    def test_the_imports_undone(self):
        db = mock.Mock()   # weakened: a database that only fails
        db.execute.side_effect = failing(*self.TORN)
        self.assertEqual(watch_store._undone(db, self.pid), set())
        db.execute.side_effect = busy = failing(*self.BUSY)
        with self.assertRaises(sqlite3.OperationalError) as e:
            watch_store._undone(db, self.pid)
        self.assertIs(e.exception, busy)

    def test_the_imports_a_table_names(self):
        with database() as db:
            with (mock.patch.object(watch_store, "_named", side_effect=failing(*self.TORN)),   # weakened: each table damaged
                  self.assertLogs("sanguity", "ERROR")):
                self.assertEqual(watch_store._named_anywhere(db), set())
            with (mock.patch.object(watch_store, "_named", side_effect=failing(*self.BUSY)),   # weakened: a phone that's busy
                  self.assertRaises(sqlite3.OperationalError)):
                watch_store._named_anywhere(db)

    def test_watch_data_that_isnt_all_there_is_noted(self):
        for all_ in (True, False):
            with (self.subTest(all_=all_), database() as db, mock.patch.object(phone_damage, "_met", set()) as met,   # weakened: none met yet
                  mock.patch.object(watch_store, "_best", lambda *a: ({}, set(), all_))):   # weakened: whether all of it could be read
                self.addCleanup(watch_store._lacking.discard, self.pid)
                watch_store.load(db, self.pid)
                self.assertEqual(self.pid in met, not all_)

    def test_what_a_transaction_asks_ahead(self):
        """A damaged value is met again where it's needed; anything else is raised at once."""
        with database() as db:
            for e in (ValueError("made up"), crypto.KeyError_("made up")):
                with mock.patch.object(medications, "_whole", side_effect=e), medications.ahead(db, self.pid):   # weakened: a value that can't be read
                    self.assertNotIn(id(db), medications._ahead)
            with (mock.patch.object(medications, "_whole", side_effect=failing(*self.BUSY)), self.assertRaises(sqlite3.OperationalError)):   # weakened: a phone that's busy
                with medications.ahead(db, self.pid):
                    self.fail("it went on")

    def test_the_settings_that_are_damaged(self):
        with database() as db:
            uid, one, more = person_id(), *settings.LOST_SAID
            self.assertEqual(settings.lost_said(db, uid), "")
            settings.put(db, "person.birthDate", "1980-02-03", "profile", pid=self.pid)
            self.assertEqual(settings.lost_said(db, uid), "")
            db.execute("UPDATE settings SET value=NULL, sealed='x' WHERE key='person.birthDate' AND profile_id=?", (self.pid,))
            self.assertEqual(settings.lost_said(db, uid), one.format("the birth date (Robin Fairweather)"))
            db.execute("INSERT INTO settings(key, value, user_id, changed) VALUES('units', 'x', ?, 1)", (uid,))
            self.addCleanup(self.clear, "DELETE FROM settings WHERE key='units'")
            self.assertEqual(settings.lost_said(db, uid), more.format("the units and the birth date (Robin Fairweather)"))
            with mock.patch.object(phone_damage, "people", lambda db: ([], True)):   # weakened: its row can't be read, so it has no name to say
                self.assertEqual(settings.lost_said(db, uid), one.format("the units"))

    def clear(self, sql):
        with database() as db:
            db.execute(sql)

    def tearDown(self):
        self.clear("DELETE FROM settings WHERE key='person.birthDate'")


class Outside(unittest.TestCase):
    HOST = "records.example.org"   # fictional

    def test_every_way_out_refuses(self):
        recorded = []
        permit = net.Permit("Testing", {self.HOST}, record=lambda host, purpose: recorded.append(host))
        url = f"https://{self.HOST}/"
        doors = {"policy": lambda: net.policy(permit, self.HOST), "connection": lambda: net.connection(permit, url),
                 "resolve": lambda: net.resolve(permit, url), "probe": lambda: net.probe(permit, url),
                 "open_socket": lambda: net.open_socket(self.HOST, 443),
                 "open_socket at an address": lambda: net.open_socket(self.HOST, 443, ip="198.51.100.7")}
        # weakened: POLICY and ADDRESS_POLICY are opened up so only phone mode's refusal can stop each door
        with self.no_network(), mock.patch.object(net, "POLICY", lambda purpose, host: None), \
                mock.patch.object(net, "ADDRESS_POLICY", lambda ip: None):   # weakened: as above, opened so only phone mode refuses
            for name, door in doors.items():
                with self.assertRaises(net.Refused, msg=name) as refused:
                    door()
                self.assertEqual(str(refused.exception), net.PHONE_SAID, name)
        self.assertEqual(recorded, [])

    def test_an_outbound_proxy_is_not_asked(self):
        # weakened: a proxy is configured so the test shows phone mode never asks it
        with self.no_network(), mock.patch.object(net, "PROXY", lambda: net.Proxy("http", "proxy.example.org", 3128)):
            self.assertIs(net.proxy_answers(), True)

    @contextlib.contextmanager
    def no_network(self):
        with mock.patch.object(net.socket, "getaddrinfo", side_effect=AssertionError("looked a name up")), \
                mock.patch.object(net.socket, "create_connection", side_effect=AssertionError("connected")):
            yield

    def test_only_what_reads_files_runs(self):
        self.assertEqual(main.background_workers(), [jobs, phone_words])


class Log(unittest.TestCase):
    def test_an_errors_place_holds_no_path(self):
        try:
            raise ValueError("/a/made-up/path")
        except ValueError as e:
            record = main.log.makeRecord("sanguity", 40, __file__, 1, "x", (), (type(e), e, e.__traceback__))
            want = tracebacks.places(e)
        self.assertTrue(main.QuietTracebacks().filter(record))
        self.assertEqual((record.exc_text, record.exc_info), (want, None))
        self.assertNotIn("made-up", want)
        self.assertNotIn(ROOT, want)

    def test_a_refused_request_leaves_no_path_or_header(self):
        with self.assertLogs(main.audit, "WARNING") as said:
            inside("POST", "/api/profiles", {"name": "Ben"}, {"x-sanguity": "", "origin": "https://ben.example.org"})
            with given.settings(PUBLIC_ORIGINS="https://health.example.org"):
                self.assertEqual(client.get("/api/profiles/7/labs/ben", headers={"Host": "ben.example.org"}).status_code, 400)
        lines = [json.loads(r.getMessage().split(" ", 1)[1]) for r in said.records]
        self.assertEqual([set(x) for x in lines], [{"at", "event"}] * 2)
        self.assertEqual([x["event"] for x in lines], ["csrf.refused", "host.refused"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
