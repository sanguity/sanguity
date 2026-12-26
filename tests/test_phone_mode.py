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
import asyncio, contextlib, io, json, os, shutil, sqlite3, subprocess, sys, tempfile, threading, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-phone-test-")
os.environ["CONNECTED_SOURCES"] = "1"   # connected sources on, so their routes are here to be refused
KEY = b"k" * 32   # made up, handed over as the app does
FOLDERS = ("records", "keys", "backups", "watch-keys")


def data_env(tmp: str) -> dict[str, str]:
    """The environment that points the app at data folder tmp, in phone mode."""
    return dict(SANGUITY_DATA=tmp, SANGUITY_RECORDS=os.path.join(tmp, "records"), SANGUITY_BUILD=os.path.join(tmp, "no-build"),
                SANGUITY_WATCH_FILE=os.path.join(tmp, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(tmp, "www"),
                SANGUITY_BACKUPS=os.path.join(tmp, "backups"), SANGUITY_WATCH_KEYS=os.path.join(tmp, "watch-keys", "keys.json"),
                SANGUITY_KEY_FILE=os.path.join(tmp, "keys", "data_key"), SANGUITY_PHONE="1", SANGUITY_DEMO="",
                SANGUITY_SERVE_STATIC="1")   # the app has its pages, so their refusal is the mode's


os.environ.update(data_env(TMP))
for d in FOLDERS:
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from fastapi import HTTPException   # noqa: E402
from fastapi.testclient import TestClient   # noqa: E402
from starlette.requests import Request   # noqa: E402
from starlette.websockets import WebSocketDisconnect   # noqa: E402

from server import accounts, config, crypto, db as dbm, jobs, main, net, phone, phone_more, phone_words, route_policy as rp, security as sec   # noqa: E402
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
        paths = (("POST", f"{at}/edits"), ("POST", f"{at}/same"), ("PUT", f"{at}/latest/seen"), ("POST", f"{at}/phone/add"), ("POST", f"{at}/phone/doses"),
                 ("POST", f"{at}/jobs/1/review"), ("POST", f"{at}/jobs/1/add"), ("POST", "/api/profiles"))
        bad = (b"NaN", b"-Infinity", b"1e400", b"-1e400", b"9" * 5000, b"[" * 40 + b"]" * 40, b"[" * 100_000, b'{"x":' * 200 + b"1" + b"}" * 200)
        for method, path in paths:
            for value in bad:
                for body in (value, b'{"name": "x", "patch": {"value": %s}}' % value):
                    with self.subTest(path=path, body=body[:60]):
                        r = inside(method, path, body)
                        self.assertEqual((r.status_code, r.json()), (400, {"detail": "That can't be read."}))
        self.assertEqual(inside("POST", f"{at}/edits", b"[1e400]", {"content-type": "application/vnd.x+json; charset=utf-8"}).status_code, 400)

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
