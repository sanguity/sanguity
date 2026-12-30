#!/usr/bin/env python3
"""Off-site backups (#156), slice 7: the WebDAV target (server/offsite_webdav.py), its wiring in offsite_jobs.py,
routes_offsite.py and offsite_recover.py, against an in-process fake WebDAV server (tests/fakewebdav.py) on 127.0.0.1
only reached through server/net.py. Fictional passwords and fictional data only.

  python3 tests/test_offsite_webdav.py
"""
import atexit, contextlib, hashlib, io, json, logging, os, re, shutil, stat, subprocess, sys, tempfile, time, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-offsite-webdav-test-")
atexit.register(shutil.rmtree, TMP, True)
DATA, FOLDER = os.path.join(TMP, "data"), os.path.join(TMP, "backups")
KEYS = os.path.join(TMP, "keys")
STORE = os.path.join(TMP, "watch")
os.environ.update(
    SANGUITY_DATA=DATA,
    SANGUITY_RECORDS=os.path.join(TMP, "records"),
    SANGUITY_BUILD=os.path.join(DATA, "build"),
    SANGUITY_WATCH_FILE=os.path.join(STORE, "public", "daily.json"),
    SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
    SANGUITY_WATCH_STORE=STORE,
    SANGUITY_WATCH_KEYS=os.path.join(STORE, "keys", "receiver-secrets.json"),
    PASSWORD_MIN_LENGTH="12",
    SANGUITY_KEY_FILE=os.path.join(KEYS, "data_key"),
    SANGUITY_BACKUPS=FOLDER,
)
for d in ("data", "records", "keys", "watch/public", "watch/keys", "backups"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from fastapi.testclient import TestClient   # noqa: E402

from server import (   # noqa: E402
    accounts, backup, config, crypto, db as dbm, main, net, offsite, offsite_jobs, offsite_recover, offsite_webdav,
    outside, settings,
)
from tests import fakewebdav, netguard   # noqa: E402

PURPOSE = "Off-site backups"
USER = fakewebdav.USER
PASSWORD = fakewebdav.PASSWORD
E = offsite_webdav.WebDAVError
P1 = bytes(range(16))
H = {"X-Sanguity": "1"}
ADMIN_PW = "harbour lantern pebble crow"
SETUP_PY = os.path.join(ROOT, "docker", "setup.py")
CLIENT = None


def setUpModule():
    crypto.make_key_file(config.KEY_FILE)
    dbm.init()
    netguard.install()


def tearDownModule():
    netguard.uninstall()
    netguard.check()


def make(fake=None, permit=None, **kw):
    contacts, waits = [], []
    endpoint = kw.pop("endpoint", fake.url if fake else "https://cloud.example.test/remote.php/dav/files/alice")
    if permit is None:
        hosts = kw.pop("hosts", None)
        permit = net.Permit(PURPOSE, hosts if hosts is not None else {net.host_of(endpoint)},
                            lambda host, purpose: contacts.append((host, purpose)))
    args = dict(endpoint=endpoint, prefix="sanguity", user=USER, password=PASSWORD, sleep=waits.append)
    args.update(kw)
    t = offsite_webdav.Target(permit, **args)
    t.contacts, t.waits = contacts, waits
    return t


def fictional(n, seed=b"wd7"):
    out, i = bytearray(), 0
    while len(out) < n:
        out += hashlib.sha256(seed + i.to_bytes(8, "big")).digest()
        i += 1
    return bytes(out[:n])


class WithFake(unittest.TestCase):
    require_mkcol = False
    quota = (50 * 1024**3, 1024**3)

    def setUp(self):
        self.fake = fakewebdav.FakeWebDAV(quota=self.quota, require_mkcol=self.require_mkcol)
        self.fake.start()
        self.addCleanup(self.fake.stop)
        self.dir = tempfile.mkdtemp(dir=TMP)

    def file(self, name, data):
        path = os.path.join(self.dir, name)
        with open(path, "wb") as f:
            f.write(data)
        return path


class Dates(unittest.TestCase):
    def test_a_time_past_the_calendar_isn_t_a_time(self):
        self.assertEqual(offsite_webdav._when("Tue, 01 Dec 2026 10:00:00 GMT"), 1796119200)
        for bad in ("9999-12-31T23:59:59-23:59", "Fri, 31 Dec 9999 23:59:59 GMT", "Thu, 01 Jan 1970 00:00:00 GMT", "x"):
            self.assertIsNone(offsite_webdav._when(bad), bad)


class AddressAndSecurity(unittest.TestCase):
    def test_bad_addresses_refused_before_request(self):
        for bad in (
            "ftp://cloud.example.test/dav",
            "https://user:zq7-secret-pw@cloud.example.test/dav",
            "https://cloud.example.test/dav?x=1",
            "https://cloud.example.test/dav#frag",
            "cloud.example.test/dav",
            "",
        ):
            with self.subTest(bad=bad), self.assertRaises(E) as cm:
                make(endpoint=bad)
            self.assertEqual(cm.exception.said, E.BAD_ADDRESS)
            self.assertNotIn("zq7-secret-pw", str(cm.exception))

    def test_missing_credentials_refused(self):
        for kw in ({"user": ""}, {"password": ""}, {"user": "a:b"}, {"password": "bad\nline"}):
            with self.subTest(kw=kw), self.assertRaises(E) as cm:
                make(**kw)
            self.assertEqual(cm.exception.said, E.NO_SIGN_IN)
            self.assertNotIn("bad", str(cm.exception))

    def test_http_only_to_local_address(self):
        with mock.patch.object(net, "resolve", return_value=["93.184.215.14"]):   # weakened: a public address without asking DNS
            t = make(endpoint="http://cloud.example.test/dav")
            with self.assertRaises(E) as cm:
                t.list()
            self.assertEqual(cm.exception.said, E.NOT_LOCAL.format(host="cloud.example.test"))
            self.assertNotIn(PASSWORD, str(cm.exception))

        t_ip = make(endpoint="http://93.184.215.14/dav")
        with self.assertRaises(E) as cm:
            t_ip.list()
        self.assertEqual(cm.exception.said, E.NOT_LOCAL.format(host="93.184.215.14"))

    def test_xxe_entity_oversized_and_malformed_xml_refused(self):
        fake = fakewebdav.FakeWebDAV()
        fake.start()
        self.addCleanup(fake.stop)
        t = make(fake)
        for attr in ("doctype_next", "entity_next", "huge_next", "bad_xml_next"):
            with self.subTest(fault=attr):
                setattr(fake, attr, True)
                with self.assertRaises(E) as cm:
                    t.list()
                self.assertEqual(cm.exception.said, E.LIST_TOO_MANY if attr == "huge_next" else E.NOT_WEBDAV)
                self.assertIsNone(cm.exception.__context__)

    def test_unpermitted_host_refused_by_net_gateway(self):
        fake = fakewebdav.FakeWebDAV()
        fake.start()
        self.addCleanup(fake.stop)
        t = make(fake, hosts={"other.example.test"})
        with self.assertRaises(net.Refused):
            t.list()
        self.assertEqual(fake.requests, [])

    def test_secret_never_in_errors_or_logs(self):
        fake = fakewebdav.FakeWebDAV()
        fake.start()
        self.addCleanup(fake.stop)
        buf = io.StringIO()
        handler = logging.StreamHandler(buf)
        logger = logging.getLogger("sanguity.offsite")
        logger.addHandler(handler)
        self.addCleanup(logger.removeHandler, handler)
        t = make(fake, password=PASSWORD)
        fake.fail("PROPFIND", 401, times=1)
        with self.assertRaises(E) as cm:
            t.list()
        self.assertNotIn(PASSWORD, str(cm.exception))
        self.assertNotIn(PASSWORD, buf.getvalue())
        self.assertEqual(cm.exception.said, E.UNAUTHORIZED)


class Operations(WithFake):
    def test_write_list_read_delete_and_permit_recorded(self):
        t = make(self.fake)
        body = b"sanguity test payload"
        t.write("sanguity-test-1.txt", body)
        listed = t.list()
        self.assertEqual([x["name"] for x in listed], ["sanguity-test-1.txt"])
        self.assertEqual(listed[0]["size"], len(body))
        self.assertIsInstance(listed[0]["at"], int)
        self.assertEqual(t.read("sanguity-test-1.txt"), body)
        t.delete("sanguity-test-1.txt")
        self.assertEqual(t.list(), [])
        t.delete("sanguity-test-1.txt")   # deleting missing is ok
        self.assertEqual(t.contacts, [(self.fake.host, PURPOSE)])

    def test_list_ignores_subfolders_and_handles_absolute_hrefs(self):
        self.fake.full_href = True
        self.fake.put_object("sanguity/sanguity-backup-20261211-030000.tar.gz.sge", b"abc")
        self.fake.put_object("sanguity/nested/ignored.sge", b"xyz")
        t = make(self.fake)
        listed = t.list()
        self.assertEqual([(x["name"], x["size"]) for x in listed],
                         [("sanguity-backup-20261211-030000.tar.gz.sge", 3)])

    def test_put_streams_verifies_getcontentlength_and_reports_progress(self):
        t = make(self.fake)
        data = fictional(200_000)
        sha = hashlib.sha256(data).hexdigest()
        path = self.file("copy.sge", data)
        seen = []
        t.put("sanguity-backup-20261211-030000.tar.gz.sge", path, sha, lambda d, n: seen.append((d, n)))
        self.assertEqual(self.fake.stored("sanguity/sanguity-backup-20261211-030000.tar.gz.sge"), data)
        self.assertEqual(seen[-1], (len(data), len(data)))
        self.assertTrue(any(m == "PROPFIND" and depth == "0" for m, _, depth, _ in self.fake.requests))

    def test_put_refuses_mismatched_propfind_length(self):
        t = make(self.fake)
        data = fictional(1000)
        sha = hashlib.sha256(data).hexdigest()
        path = self.file("copy.sge", data)
        self.fake.wrong_length_next_propfind = True
        with self.assertRaises(E) as cm:
            t.put("sanguity-backup-20261211-030000.tar.gz.sge", path, sha)
        self.assertEqual(cm.exception.said, E.WRONG_SIZE)

    def test_put_413_and_dropped_upload_name_upload_limit(self):
        t = make(self.fake)
        data = fictional(4096)
        sha = hashlib.sha256(data).hexdigest()
        path = self.file("big.sge", data)
        self.fake.fail("PUT", 413, times=1)
        with self.assertRaises(E) as cm:
            t.put("sanguity-backup-20261211-030000.tar.gz.sge", path, sha)
        self.assertIn("upload size limit", cm.exception.said.lower())

        self.fake.drop_put_left = offsite_webdav.TRIES
        self.fake.requests.clear()
        with self.assertRaises(E) as cm:
            t.put("sanguity-backup-20261211-030000.tar.gz.sge", path, sha)
        self.assertIn("upload size limit", cm.exception.said.lower())

    def test_put_creates_missing_parent_folder_with_mkcol(self):
        self.fake.require_mkcol = True
        t = make(self.fake, prefix="nested/sanguity")
        data = b"hello"
        sha = hashlib.sha256(data).hexdigest()
        path = self.file("a.sge", data)
        t.put("sanguity-backup-20261211-030000.tar.gz.sge", path, sha)
        self.assertEqual(self.fake.stored("nested/sanguity/sanguity-backup-20261211-030000.tar.gz.sge"), data)
        self.assertTrue(any(m == "MKCOL" and st == 201 for m, _, _, st in self.fake.requests))

    def test_get_streams_chunked_and_refuses_truncation(self):
        t = make(self.fake)
        data = fictional(100_000)
        self.fake.put_object("sanguity/a.sge", data)
        dest = os.path.join(self.dir, "out.sge")
        seen = []
        n = t.get("a.sge", dest, lambda d, total: seen.append((d, total)), most=len(data))
        self.assertEqual(n, len(data))
        self.assertEqual(stat.S_IMODE(os.stat(dest).st_mode), 0o600)
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), data)
        self.assertEqual(seen[-1], (len(data), len(data)))

        dest2 = os.path.join(self.dir, "out2.sge")
        self.fake.chunked_next_get = True
        self.assertEqual(t.get("a.sge", dest2, most=len(data)), len(data))
        with open(dest2, "rb") as f:
            self.assertEqual(f.read(), data)

        dest3 = os.path.join(self.dir, "out3.sge")
        self.fake.truncate_next_get = True
        with self.assertRaises(E) as cm:
            t.get("a.sge", dest3, most=len(data))
        self.assertEqual(cm.exception.said, E.SHORT)
        self.assertFalse(os.path.exists(dest3))

    def test_delete_403_says_no_delete(self):
        t = make(self.fake)
        self.fake.put_object("sanguity/a.sge", b"x")
        self.fake.fail("DELETE", 403, times=1)
        with self.assertRaises(E) as cm:
            t.delete("a.sge")
        self.assertEqual(cm.exception.said, E.NO_DELETE)

    def test_test_connection_reports_quota_and_respects_storage_mode(self):
        t = make(self.fake)
        steps = t.test(deletes="sanguity")
        self.assertEqual([s["step"] for s in steps], ["write", "list", "read", "delete", "quota"])
        self.assertTrue(all(s["ok"] for s in steps), steps)
        self.assertIn("GB", steps[-1]["said"])
        self.assertEqual(self.fake.keys("sanguity"), [])

        steps_st = t.test(deletes="storage")
        self.assertTrue(all(s["ok"] for s in steps_st), steps_st)
        self.assertIn("My storage does", steps_st[3]["said"])
        left = [k for k in self.fake.keys("sanguity") if k.startswith("sanguity-test-")]
        self.assertEqual(len(left), 1)

    def test_test_connection_handles_missing_quota(self):
        self.fake.quota = None
        t = make(self.fake)
        steps = t.test(deletes="sanguity")
        self.assertTrue(all(s["ok"] for s in steps), steps)
        self.assertEqual(steps[-1]["step"], "quota")
        self.assertIn("didn't report", steps[-1]["said"])


class Integration(unittest.TestCase):
    """WebDAV wired into offsite.py, offsite_jobs.py, routes_offsite.py and offsite_recover.py."""

    def setUp(self):
        self.fake = fakewebdav.FakeWebDAV()
        self.fake.start()
        self.addCleanup(self.fake.stop)
        self.db = dbm.connect()
        self.addCleanup(self.db.close)
        for k in list(settings.SETTINGS):
            if k.startswith("offsite."):
                self.db.execute(f"DELETE FROM settings WHERE key=? AND {settings.INSTALL_ROWS}", (k,))
        self.db.execute("DELETE FROM offsite_runs")
        self.db.execute("DELETE FROM offsite_copies")
        offsite.set_storage_secret(self.db, None)
        offsite.set_recovery_entropy(self.db, None)
        settings.forget_saved()
        offsite_jobs._TESTED.clear()

    def test_storage_secret_password_round_trip(self):
        offsite.set_storage_secret(self.db, {"password": PASSWORD})
        self.assertEqual(offsite.storage_secret(self.db), {"password": PASSWORD})
        raw = dbm.meta_get(self.db, offsite.SECRET_META)
        self.assertNotIn(PASSWORD, raw)
        with self.assertRaises(ValueError):
            offsite.set_storage_secret(self.db, {"password": "bad\nline"})

    def test_offsite_jobs_config_test_and_upload_webdav(self):
        vals = {
            "kind": "webdav", "endpoint": self.fake.url, "prefix": "sanguity", "user": USER,
            "deletes": "sanguity", "lock_days": 0,
        }
        got = offsite_jobs.test_values(self.db, vals, {"password": PASSWORD})
        self.assertTrue(got["ok"], got)
        self.assertTrue(offsite_jobs.tested(vals, {"password": PASSWORD}))
        settings.put(self.db, "offsite.kind", "webdav")
        settings.put(self.db, "offsite.endpoint", self.fake.url)
        settings.put(self.db, "offsite.prefix", "sanguity")
        settings.put(self.db, "offsite.user", USER)
        settings.put(self.db, "offsite.escrow", False)
        offsite.set_storage_secret(self.db, {"password": PASSWORD})
        settings.forget_saved()
        cfg = offsite_jobs.config(self.db)
        self.assertEqual(cfg.kind, "webdav")
        self.assertIn(self.fake.host, offsite_jobs.hosts())

        bk_path = backup.create(dest=FOLDER)
        self.addCleanup(lambda: os.path.exists(bk_path) and os.remove(bk_path))
        bk_name = os.path.basename(bk_path)
        rid = offsite_jobs.submit(self.db, "upload", actor="test")
        offsite_jobs.run(rid)
        row = self.db.execute("SELECT state, message FROM offsite_runs WHERE id=?", (rid,)).fetchone()
        self.assertEqual(row["state"], "done", row["message"])
        self.assertIn(offsite.object_name(bk_name), self.fake.keys("sanguity"))

    def test_unknown_xml_encoding_refused(self):
        t = make(self.fake)
        bad_enc = b'<?xml version="1.0" encoding="nonexistent"?><d:multistatus xmlns:d="DAV:"/>'
        with mock.patch.object(t, "_request", return_value=(207, {}, bad_enc)):
            with self.assertRaises(E) as cm:
                t.list()
            self.assertEqual(cm.exception.said, E.NOT_WEBDAV)
            with self.assertRaises(E) as cm:
                t._remote_length("/remote.php/dav/files/alice/sanguity/a.sge")
            self.assertEqual(cm.exception.said, E.NOT_WEBDAV)
            self.assertIsNone(t.quota())

    def test_chunked_read_and_get_error_mid_body_raises_short_and_cleans_up(self):
        class BrokenResp:
            status = 200
            def __init__(self):
                self._n = 0
            def getheader(self, name):
                return None
            def read(self, n):
                if self._n == 0:
                    self._n += 1
                    return b"partial"
                raise ConnectionResetError("reset")

        class FakeConn:
            def close(self):
                pass

        t = make(self.fake)
        with mock.patch.object(t, "_request", return_value=(BrokenResp(), FakeConn())):
            with self.assertRaises(E) as cm:
                t.read("a.sge", most=1024)
            self.assertEqual(cm.exception.said, E.SHORT)
            self.assertTrue(cm.exception.retry)

        dest = os.path.join(TMP, "partial-chunked.sge")
        with mock.patch.object(t, "_request", return_value=(BrokenResp(), FakeConn())):
            with self.assertRaises(E) as cm:
                t.get("a.sge", dest, most=1024)
            self.assertEqual(cm.exception.said, E.SHORT)
            self.assertTrue(cm.exception.retry)
        self.assertFalse(os.path.exists(dest))

    def test_remote_length_and_list_validate_href_status_host_and_collection(self):
        t = make(self.fake)
        bad_propfind = (
            b'<?xml version="1.0" encoding="utf-8"?><d:multistatus xmlns:d="DAV:">'
            b'<d:response><d:href>/remote.php/dav/files/alice/sanguity/other.sge</d:href>'
            b'<d:propstat><d:prop><d:getcontentlength>10</d:getcontentlength></d:prop>'
            b'<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>'
            b'<d:response><d:href>/remote.php/dav/files/alice/sanguity/a.sge</d:href>'
            b'<d:status>HTTP/1.1 404 Not Found</d:status>'
            b'<d:propstat><d:prop><d:getcontentlength>10</d:getcontentlength></d:prop>'
            b'<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>'
            b'<d:response><d:href>/remote.php/dav/files/alice/sanguity/a.sge</d:href>'
            b'<d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype>'
            b'<d:getcontentlength>10</d:getcontentlength></d:prop>'
            b'<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>'
            b'</d:multistatus>'
        )
        with mock.patch.object(t, "_request", return_value=(207, {}, bad_propfind)):
            self.assertIsNone(t._remote_length("/remote.php/dav/files/alice/sanguity/a.sge"))

        def entry(href, props=b"<d:getcontentlength>5</d:getcontentlength>", status=b""):
            return (b"<d:response><d:href>" + href + b"</d:href>" + status + b"<d:propstat><d:prop>" + props
                    + b"</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>")

        def listing(*entries):
            return (b'<?xml version="1.0" encoding="utf-8"?><d:multistatus xmlns:d="DAV:">' + b"".join(entries)
                    + b"</d:multistatus>")
        base = b"/remote.php/dav/files/alice/sanguity/"
        folder = entry(base, b"<d:resourcetype><d:collection/></d:resourcetype>")
        good = entry(base + b"good.sge", b"<d:getcontentlength>7</d:getcontentlength>")
        refused = b"<d:status>HTTP/1.1 403 Forbidden</d:status>"
        # never one of ours, whether it can be read or not: passed over
        passed_over = [entry(base + b".."), entry(base + b"bad%0aname.sge"), entry(base + b"a%2fb.sge"),
                       entry(base + b"below/deep.sge"), entry(b"/remote.php/dav/files/alice/beside.sge"),
                       entry(base + b"notes.txt", status=refused), entry(base + b"nosize.txt", b"")]
        with mock.patch.object(t, "_request", return_value=(207, {}, listing(folder, *passed_over, good))):
            self.assertEqual([x["name"] for x in t.list()], ["good.sge"])
        # another server's, unreadable or refused: which file is missing can't be told, so nothing is listed
        for bad in (entry(b"http://[::1/bad"), entry(b"http://other.example.test" + base + b"evil.sge"),
                    entry(base + CP.encode(), status=refused), entry(base + CP.encode(), b""),
                    entry(base + b"sanguity-keys-4.sge", status=refused), entry(base, status=refused)):
            with self.subTest(bad=bad), mock.patch.object(t, "_request", return_value=(207, {}, listing(folder, bad, good))):
                with self.assertRaises(E) as cm:
                    t.list()
                self.assertEqual(cm.exception.said, E.LIST_INCOMPLETE)

    def test_webdav_lock_days_refused_and_never_noted(self):
        with TestClient(main.app, base_url="http://testserver") as c:
            offsite_jobs.stop()
            offsite_jobs._stop.clear()
            uid = accounts.create(self.db, "wdlockadmin", password=ADMIN_PW, is_admin=True)[0]
            self.addCleanup(lambda: self.db.execute("DELETE FROM users WHERE id=?", (uid,)))
            self.addCleanup(lambda: self.db.execute("DELETE FROM sessions WHERE user_id=?", (uid,)))
            self.assertEqual(c.post("/api/login", json={"username": "wdlockadmin", "password": ADMIN_PW}, headers=H).status_code, 200)
            place = {"kind": "webdav", "endpoint": self.fake.url, "prefix": "sanguity", "user": USER, "password": PASSWORD}
            self.assertEqual(c.post("/api/offsite/test", json=place, headers=H).status_code, 200)
            # PUT /api/offsite refuses lock_days > 0 for webdav
            r = c.put("/api/offsite", json={**place, "escrow": False, "key_file_kept": True, "lock_days": 30}, headers=H)
            self.assertEqual(r.status_code, 400, r.text)
            # Switching from S3 (with lock_days=30) to WebDAV forces lock_days=0
            settings.put(self.db, "offsite.kind", "s3")
            settings.put(self.db, "offsite.lockDays", 30)
            settings.forget_saved()
            r = c.put("/api/offsite", json={**place, "escrow": False, "key_file_kept": True}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["settings"]["lock_days"], 0)
            # PUT /api/offsite/policy refuses lock_days > 0 for webdav
            r = c.put("/api/offsite/policy", json={"lock_days": 14}, headers=H)
            self.assertEqual(r.status_code, 400, r.text)

        # Even if offsite.lockDays were manually non-zero in DB, upload must never call note_lock for webdav
        self.db.execute("DELETE FROM offsite_runs")
        settings.put(self.db, "offsite.lockDays", 30)
        settings.forget_saved()
        bk_path = backup.create(dest=FOLDER)
        self.addCleanup(lambda: os.path.exists(bk_path) and os.remove(bk_path))
        before_lock = offsite.lock_most(self.db)
        rid = offsite_jobs.submit(self.db, "upload", actor="test")
        offsite_jobs.run(rid)
        self.assertEqual(offsite.lock_most(self.db), before_lock)

    def test_webdav_target_id_ignores_bucket(self):
        c1 = offsite_jobs.Config("webdav", "https://cloud.example.test/dav", "", "", "sanguity", "path",
                                 "every", 7, 4, 12, "sanguity", 0, "monthly", 0, True)
        c2 = c1._replace(bucket="leftover-s3-bucket")
        self.assertEqual(offsite_jobs.target_id(c1), offsite_jobs.target_id(c2))

    def test_recover_offsite_webdav_target_and_bring(self):
        bk_path = backup.create(dest=FOLDER)
        bk_name = os.path.basename(bk_path)
        sealed_path = os.path.join(TMP, "wd-rec.sge")
        self.addCleanup(lambda: os.path.exists(sealed_path) and os.remove(sealed_path))
        k = crypto.keyring.load()[0]
        offsite.seal_file(bk_path, sealed_path, data_key=k)
        with open(sealed_path, "rb") as f:
            sealed_bytes = f.read()
        self.fake.put_object("sanguity/" + offsite.object_name(bk_name), sealed_bytes)
        self.fake.put_object("sanguity/sanguity-keys.sge", offsite.seal_envelope(P1, [k], "u1", int(time.time())))

        self.assertIn("webdav", offsite_recover.KINDS)
        tgt = offsite_recover.target(
            {"kind": "webdav", "endpoint": self.fake.url, "prefix": "sanguity", "user": USER},
            user=USER, secret=PASSWORD,
        )
        listing = tgt.list()
        keys = offsite_recover.keys_from(tgt, listing, P1)
        self.assertEqual(keys, [k])
        dest_dir = tempfile.mkdtemp(dir=TMP)
        self.addCleanup(lambda: shutil.rmtree(dest_dir, ignore_errors=True))
        cp = offsite_recover.copies(listing)[0]
        self.assertEqual(offsite_recover.bring(tgt, cp, dest_dir, keys), "placed")
        self.assertTrue(os.path.isfile(os.path.join(dest_dir, bk_name)))

    def test_routes_webdav_test_configure_and_secret_never_returned(self):
        with TestClient(main.app, base_url="http://testserver") as c:
            offsite_jobs.stop()
            offsite_jobs._stop.clear()
            uid = accounts.create(self.db, "wdadmin", password=ADMIN_PW, is_admin=True)[0]
            self.addCleanup(lambda: self.db.execute("DELETE FROM users WHERE id=?", (uid,)))
            self.addCleanup(lambda: self.db.execute("DELETE FROM sessions WHERE user_id=?", (uid,)))
            r = c.post("/api/login", json={"username": "wdadmin", "password": ADMIN_PW}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            place = {"kind": "webdav", "endpoint": self.fake.url, "prefix": "sanguity", "user": USER, "password": PASSWORD}
            r = c.post("/api/offsite/test", json=place, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            got = r.json()
            self.assertTrue(got["ok"], got)
            self.assertNotIn(PASSWORD, r.text)
            r = c.put("/api/offsite", json={**place, "escrow": False, "key_file_kept": True}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertNotIn(PASSWORD, r.text)
            g = c.get("/api/offsite", headers=H)
            self.assertEqual(g.status_code, 200)
            self.assertNotIn(PASSWORD, g.text)
            self.assertTrue(g.json()["has_secret"])
            self.assertEqual(g.json()["settings"]["kind"], "webdav")
            self.assertEqual(g.json()["settings"]["user"], USER)
            # an address that isn't one, and another one without the password, each said in WebDAV's words
            for change, said in (({"endpoint": "ftp://zq7-typed"}, settings.OFFSITE_ADDRESS_WEBDAV),
                                 ({"endpoint": self.fake.url + "/x", "password": ""}, offsite_jobs.Refused.NEW_PASSWORD),
                                 ({"user": "robin", "password": ""}, offsite_jobs.Refused.NEW_PASSWORD)):
                r = c.post("/api/offsite/test", json={**place, **change}, headers=H)
                self.assertEqual((r.status_code, r.json()["detail"]), (400, said))
            # turned off, the copies kept: the kind of sign-in kept is still known, and the same place tests with it
            r = c.post("/api/offsite/off", json={"delete_copies": False}, headers=H)
            self.assertEqual((r.status_code, r.json()["settings"]["kind"], r.json()["secret_kind"]), (200, "off", "webdav"), r.text)
            r = c.post("/api/offsite/test", json={**place, "password": ""}, headers=H)
            self.assertEqual((r.status_code, r.json().get("ok")), (200, True), r.text)

    def test_setup_recover_offsite_webdav_subprocess(self):
        bk_path = backup.create(dest=FOLDER)
        bk_name = os.path.basename(bk_path)
        sealed_path = os.path.join(TMP, "wd-sub.sge")
        self.addCleanup(lambda: os.path.exists(sealed_path) and os.remove(sealed_path))
        k = crypto.keyring.load()[0]
        offsite.seal_file(bk_path, sealed_path, data_key=k)
        with open(sealed_path, "rb") as f:
            sealed_bytes = f.read()
        self.fake.put_object("sanguity/" + offsite.object_name(bk_name), sealed_bytes)
        self.fake.put_object("sanguity/sanguity-keys.sge", offsite.seal_envelope(P1, [k], "u1", int(time.time())))
        dest_root = tempfile.mkdtemp(prefix="wd-recover-", dir=TMP)
        for sub in ("auth", "data", "backups", "watch"):
            os.makedirs(os.path.join(dest_root, sub), exist_ok=True)
        env = {
            **os.environ,
            "SANGUITY_APP": ROOT,
            "SANGUITY_AUTH": os.path.join(dest_root, "auth"),
            "SANGUITY_DATA": os.path.join(dest_root, "data"),
            "SANGUITY_BACKUPS": os.path.join(dest_root, "backups"),
            "SANGUITY_WATCH": os.path.join(dest_root, "watch"),
            "SANGUITY_KEY_FILE": os.path.join(dest_root, "auth", "data_key"),
            "PUID": str(os.getuid()),
            "PGID": str(os.getgid()),
        }
        phrase = " ".join(offsite.words_of(P1))
        answers = "\n".join(["webdav", self.fake.url, "sanguity", USER, PASSWORD, phrase, ""]) + "\n"
        r = subprocess.run([sys.executable, "-I", SETUP_PY, "recover-offsite"], input=answers, text=True,
                           capture_output=True, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn(PASSWORD, r.stdout + r.stderr)
        self.assertTrue(os.path.isfile(os.path.join(dest_root, "backups", bk_name)))


CP = "sanguity-backup-20261211-030000.tar.gz.sge"


class PlainServer(WithFake):
    """The target against what plain servers do: a PUT written in place and cut short, no MOVE, a MOVE that breaks off,
    a list that isn't whole, no dates."""

    def setUp(self):
        super().setUp()
        self.t = make(self.fake, owner="u1")
        self.good, self.new = fictional(5000, b"good"), fictional(5000, b"new")   # (one size: re-sealed copies are)

    def put(self, data, t=None, name=CP):
        (t or self.t).put(name, self.file("send.sge", data), hashlib.sha256(data).hexdigest())

    def methods(self):
        return [m for m, *_ in self.fake.requests]

    def test_an_upload_cut_short_leaves_the_file_there_as_it_was(self):
        self.put(self.good)
        for status, said in ((507, E.INSUFFICIENT_STORAGE), (0, E.UPLOAD_FAILED), (413, E.TOO_LARGE_THERE)):
            with self.subTest(status=status):
                self.fake.cut_put = ("sanguity", status)
                with self.assertRaises(E) as cm:
                    self.put(self.new)
                self.assertEqual(cm.exception.said, said)
                self.assertEqual(self.fake.keys("sanguity"), [CP])   # (nothing half sent left beside it)
                self.assertEqual(self.fake.stored("sanguity/" + CP), self.good)
                with self.assertRaises(E):
                    self.t.write("sanguity-keys-1.sge", b"an envelope")
                self.assertEqual(self.fake.keys("sanguity"), [CP])
        self.fake.cut_put = None
        self.put(self.new)
        self.assertEqual(self.fake.stored("sanguity/" + CP), self.new)

    def test_a_file_on_its_way_is_never_a_copy_or_an_envelope(self):
        name = self.t._temp_name()
        self.assertTrue(offsite_webdav.TEMP.fullmatch(name))
        self.assertIsNone(offsite.NAME.fullmatch(name))
        self.assertIsNone(offsite.ENVELOPE.fullmatch(name))
        self.fake.put_object("sanguity/" + name, self.good)
        listing = self.t.list()
        self.assertEqual((offsite_recover.copies(listing), offsite.envelope_names([i["name"] for i in listing])), ([], []))

    def test_a_server_without_move_is_refused(self):
        self.put(self.good)
        for status in (403, 405, 501):
            with self.subTest(status=status):
                self.fake.refuse_move = status
                with self.assertRaises(E) as cm:
                    self.put(self.new)
                self.assertEqual(cm.exception.said, E.NO_MOVE.format(status=status))
                steps = self.t.test()
                self.assertEqual([(s["step"], s["ok"], s["said"]) for s in steps], [("write", False, E.NO_MOVE.format(status=status))])
                self.assertEqual((self.fake.keys("sanguity"), self.fake.stored("sanguity/" + CP)), ([CP], self.good))

    def test_a_move_that_breaks_off(self):
        for how in ("before", "after", "deleted", "half"):
            with self.subTest(how=how):
                self.fake.items.clear()
                self.put(self.good)
                self.fake.drop_move = [how]
                self.put(self.new)
                self.assertEqual((self.fake.keys("sanguity"), self.fake.stored("sanguity/" + CP)), ([CP], self.new))
        self.fake.drop_move = ["before"] * offsite_webdav.TRIES
        with self.assertRaises(E):
            self.put(self.good)
        self.assertEqual((self.fake.keys("sanguity"), self.fake.stored("sanguity/" + CP)), ([CP], self.new))

    def test_a_server_known_by_another_name_behind_its_proxy(self):
        self.fake.move_host = "backend.example.test"
        self.put(self.good)
        self.assertEqual((self.fake.keys("sanguity"), self.fake.stored("sanguity/" + CP)), ([CP], self.good))

    def test_write_never_replaces_a_file(self):
        self.fake.put_object("sanguity/sanguity-keys-3.sge", b"another install's")
        with self.assertRaises(E) as cm:
            self.t.write("sanguity-keys-3.sge", b"mine")
        self.assertEqual(cm.exception.said, E.TAKEN)
        self.assertEqual((self.fake.keys("sanguity"), self.fake.stored("sanguity/sanguity-keys-3.sge")),
                         (["sanguity-keys-3.sge"], b"another install's"))

    def test_what_a_stop_left_is_cleared(self):
        now = int(time.time())
        other = make(self.fake, owner="u2")
        names = {k: t._temp_name() for k, t in (("mine", self.t), ("theirs", other), ("old", other), ("undated", other))}
        for k, at in (("mine", now), ("theirs", now), ("old", now - 8 * 86400), ("undated", 0)):
            self.fake.put_object("sanguity/" + names[k], b"half", at=at)
        self.fake.put_object("sanguity/" + CP, self.good, at=now - 400 * 86400)
        self.fake.put_object("sanguity/sanguity-sending-notes.txt", b"theirs", at=now - 400 * 86400)
        self.assertEqual(self.t.abort_stale(), 2)
        self.assertEqual(self.fake.keys("sanguity"), sorted([CP, "sanguity-sending-notes.txt", names["theirs"], names["undated"]]))
        self.assertEqual(make(self.fake).abort_stale(), 0)   # (one that doesn't know whose it is: only old ones)

    def test_a_stop_leaves_no_half_sent_copy(self):
        asked = []
        t = make(self.fake, owner="u1", stop=lambda: len(asked) > 2)
        with self.assertRaises(E) as cm:
            t.put(CP, self.file("big.sge", fictional(400_000)), hashlib.sha256(fictional(400_000)).hexdigest(),
                  lambda d, n: asked.append(d))
        self.assertEqual(cm.exception.said, E.STOPPED)
        self.assertEqual(self.fake.keys("sanguity"), [])

    def test_an_upload_stored_whole_without_an_answer_isnt_sent_again(self):
        for fault in ("lose", "504"):
            with self.subTest(fault=fault):
                self.fake.items.clear()
                self.fake.requests.clear()
                if fault == "lose":
                    self.fake.lose_put_answer = 1
                else:
                    self.addCleanup(setattr, self.fake, "_put", self.fake._put)

                    def slow(handler, path, was=self.fake._put, send=self.fake._send):   # (the proxy gave up waiting; the server hadn't)
                        # only this PUT's answer: the client's next request can come before _send is put back
                        self.fake._send = lambda h, status, *a, **k: send(h, 504, b"", **k) if h is handler else send(h, status, *a, **k)
                        try:
                            was(handler, path)
                        finally:
                            self.fake._send = send
                        return 504
                    self.fake._put = slow
                self.put(self.good)
                self.assertEqual((self.methods().count("PUT"), self.fake.keys("sanguity")), (1, [CP]))

    def test_a_server_slow_to_answer_is_waited_for(self):
        self.fake.put_wait = 1.5
        was = offsite_webdav.TIMEOUT
        self.addCleanup(setattr, offsite_webdav, "TIMEOUT", was)
        offsite_webdav.TIMEOUT = 1
        self.put(self.good)
        self.assertEqual(self.methods().count("PUT"), 1)

    def test_a_refusal_before_the_body_is_read_says_why(self):
        big = fictional(4 << 20)
        t = make(self.fake, password="zq7-not-the-password")
        with self.assertRaises(E) as cm:
            self.put(big, t)
        self.assertEqual((cm.exception.said, self.methods().count("PUT")), (E.UNAUTHORIZED, 1))
        self.fake.refuse_put_early = 413
        with self.assertRaises(E) as cm:
            self.put(big)
        self.assertEqual(cm.exception.said, E.TOO_LARGE_THERE)

    def test_a_list_that_isnt_whole_is_refused(self):
        self.put(self.good)
        for how in ("empty", "folder-507", "tail-507", "no-folder", "child-403", "no-size"):
            with self.subTest(how=how):
                self.fake.list_as = how
                with self.assertRaises(E) as cm:
                    self.t.list()
                self.assertEqual(cm.exception.said, E.LIST_INCOMPLETE)

    def test_a_folder_with_too_many_files_says_so(self):
        for i in range(4000):
            self.fake.put_object(f"sanguity/holiday-photograph-number-{i:04d}.jpeg", b"x")
        self.fake.requests.clear()
        with self.assertRaises(E) as cm:
            self.t.list()
        self.assertEqual((cm.exception.said, len(self.fake.requests)), (E.LIST_TOO_MANY, 1))

    def test_no_date_is_ever_made_up(self):
        self.fake.put_object("sanguity/notes.txt", b"x")
        for text in (None, "yesterday", "Mon, 01 Jan 99999999999999999999 00:00:00 GMT", "Thu, 01 Jan 1970 00:00:00 GMT",
                     "9999999999-01-01T00:00:00Z", "0001-01-01T00:00:00+14:00"):
            with self.subTest(text=text):
                self.fake.no_dates, self.fake.date_text = text is None, text
                self.assertEqual(self.t.list(), [{"name": "notes.txt", "size": 1, "at": None}])
                for name in (CP, "sanguity-keys-2.sge"):
                    self.fake.put_object("sanguity/" + name, self.good)
                    with self.assertRaises(E) as cm:
                        self.t.list()
                    self.assertEqual(cm.exception.said, E.NO_DATE)
                    del self.fake.items[fakewebdav.ROOT_PATH + "/sanguity/" + name]
                steps = self.t.test()
                self.assertEqual([(s["step"], s["ok"]) for s in steps], [("write", True), ("list", False)])
                self.assertEqual(steps[-1]["said"], E.NO_DATE)
                self.assertEqual(self.fake.keys("sanguity"), ["notes.txt"])
        # recovery finds a copy by its name: a server without dates doesn't keep it from being brought back
        self.fake.put_object("sanguity/" + CP, self.good)
        tgt = offsite_recover.target({"kind": "webdav", "endpoint": self.fake.url, "prefix": "sanguity", "user": USER},
                                     user=USER, secret=PASSWORD)
        self.assertEqual([c["name"] for c in offsite_recover.copies(tgt.list())], [offsite.backup_name(CP)])


class OverTls(unittest.TestCase):
    """The waits of an upload over HTTPS, whose sockets can be readable without an answer (TLS 1.3's session tickets)."""

    def each(self):
        """(the TLS version's name, a server of at most that version) for 1.2 and 1.3, its certificate trusted."""
        import ssl
        from tests import shl_server
        folder = tempfile.mkdtemp(dir=TMP)
        cert, key = shl_server._cert(folder)
        real = net.tls_context

        def trusting():
            ctx = real()
            ctx.load_verify_locations(cert)
            return ctx
        with mock.patch.object(net, "tls_context", trusting):   # weakened: the test's own certificate trusted besides the system's; every check runs
            for version in (ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_3):
                fake = fakewebdav.FakeWebDAV()
                fake.start((cert, key), version)
                self.addCleanup(fake.stop)
                with self.subTest(tls=version.name):
                    yield fake

    def file(self, data):
        path = os.path.join(tempfile.mkdtemp(dir=TMP), "send.sge")
        with open(path, "wb") as f:
            f.write(data)
        return path, hashlib.sha256(data).hexdigest()

    def test_an_upload_and_a_slow_answer(self):
        data = fictional(300_000)
        for fake in self.each():
            fake.put_wait = 2.5   # (longer than a look for a stop)
            t = make(fake)
            t.put(CP, *self.file(data))
            t.write("sanguity-keys.sge", b"an envelope")
            self.assertEqual((fake.stored("sanguity/" + CP), fake.stored("sanguity/sanguity-keys.sge")), (data, b"an envelope"))
            self.assertEqual([m for m, *_ in fake.requests].count("PUT"), 2)

    def test_a_stop_is_seen_while_the_answer_is_waited_for(self):
        path, sha = self.file(fictional(300_000))
        for fake in self.each():
            for send in (lambda t: t.put(CP, path, sha), lambda t: t.write("sanguity-keys.sge", b"an envelope")):
                fake.put_wait, start = 9, time.monotonic()
                t = make(fake, stop=lambda: time.monotonic() - start > 1.5)
                with self.assertRaises(E) as cm:
                    send(t)
                took = time.monotonic() - start
                self.assertEqual(cm.exception.said, E.STOPPED)
                self.assertLess(took, 6)

    def test_a_refusal_before_the_body_is_read_says_why(self):
        path, sha = self.file(fictional(8 << 20))
        for fake in self.each():
            fake.refuse_put_early, start = 413, time.monotonic()
            with self.assertRaises(E) as cm:
                make(fake).put(CP, path, sha)
            self.assertIn("upload size limit", cm.exception.said)   # (a closed TLS connection can take the answer with it)
            self.assertLess(time.monotonic() - start, 3 * offsite_webdav.EARLY + 5)

    def test_an_answer_that_never_comes_ends_the_wait(self):
        for name, value in (("TIMEOUT", 2), ("TRIES", 1)):
            self.addCleanup(setattr, offsite_webdav, name, getattr(offsite_webdav, name))
            setattr(offsite_webdav, name, value)
        for fake in self.each():
            fake.put_wait, start = 9, time.monotonic()
            t = make(fake)
            with mock.patch.object(t, "_arrived", return_value=None), self.assertRaises(E):   # weakened: only the wait is tested here
                t.write("sanguity-keys.sge", b"an envelope")
            self.assertTrue(1.5 < time.monotonic() - start < 6)

    def test_only_webdav_looks_for_a_stop_inside_a_read(self):
        """net._Until's tick is off unless set, and nothing else sets it: S3's reads and a Health Link's stay as they were."""
        self.assertIsNone(net._Until.tick)
        setting = []
        for folder, _, files in os.walk(os.path.join(ROOT, "server")):
            for name in files:
                if name.endswith(".py"):
                    with open(os.path.join(folder, name), encoding="utf-8") as f:
                        if re.search(r"\b(?:sock|_Until)\.tick\b|\btick = None", f.read()):
                            setting.append(name)
        self.assertEqual(sorted(setting), ["net.py", "offsite_webdav.py"])


class PlainRuns(unittest.TestCase):
    """The off-site thread's runs against the same: what a run that ends badly leaves, and what the next one makes of it."""

    def setUp(self):
        self.fake = fakewebdav.FakeWebDAV()
        self.fake.start()
        self.addCleanup(self.fake.stop)
        self.db = dbm.connect()
        self.addCleanup(self.db.close)
        for t in ("offsite_runs", "offsite_copies"):
            self.db.execute("DELETE FROM " + t)
        dbm.meta_set(self.db, offsite.LOCK_META, None)
        self.set(kind="webdav", endpoint=self.fake.url, prefix="sanguity", user=USER, escrow=True, deletes="sanguity",
                 lockDays=0, keepDaily=7, keepWeekly=4, keepMonthly=12)
        offsite.set_storage_secret(self.db, {"password": PASSWORD})
        offsite.set_recovery_entropy(self.db, P1)
        waits = offsite_webdav.WAITS
        self.addCleanup(setattr, offsite_webdav, "WAITS", waits)
        offsite_webdav.WAITS = (0, 0)
        offsite_jobs._stop.clear()   # (set by the app a test before this one stopped)
        self.now = int(time.time())
        self.addCleanup(self.no_backups)

    def no_backups(self):
        for p in backup.list_backups():
            os.remove(p)

    def set(self, **kw):
        for k, v in kw.items():
            settings.put(self.db, "offsite." + k, v)
        settings.forget_saved()

    def backup(self):
        """A backup alone in the backups folder, a second newer than any before it."""
        names = [os.path.basename(p) for p in backup.list_backups()]
        while True:
            self.no_backups()
            name = os.path.basename(backup.create(dest=FOLDER))
            if name not in names:
                return name
            time.sleep(0.3)

    def go(self, kind, after=0, **kw):
        now = self.now + after
        self.fake.clock = lambda: now
        rid = offsite_jobs.submit(self.db, kind, actor="test", now=now, **kw)
        offsite_jobs.run(rid, now)
        r = dict(self.db.execute("SELECT * FROM offsite_runs WHERE id=?", (rid,)).fetchone())
        return r["state"], r["message"], json.loads(r["result"] or "null")

    def envelopes(self):
        """{an envelope's name: whether the phrase opens it}."""
        out = {}
        for n in self.fake.keys("sanguity"):
            if offsite.ENVELOPE.fullmatch(n):
                try:
                    offsite.open_envelope(self.fake.stored("sanguity/" + n), P1)
                    out[n] = True
                except offsite.Refused:
                    out[n] = False
        return out

    def recovers(self):
        tgt = offsite_recover.target({"kind": "webdav", "endpoint": self.fake.url, "prefix": "sanguity", "user": USER},
                                     user=USER, secret=PASSWORD)
        return len(offsite_recover.keys_from(tgt, tgt.list(), P1)) > 0

    def test_the_only_key_envelope_outlives_a_write_cut_short(self):
        self.backup()
        self.assertEqual(self.go("upload")[0], "done")
        self.assertEqual(self.envelopes(), {"sanguity-keys.sge": True})
        week, had = 4 * 86400, self.fake.keys("sanguity")
        faults = [("cut_put", ("sanguity-", 507)), ("cut_put", ("sanguity-", 0)), ("refuse_move", 405),
                  ("drop_move", ["before"] * 9), ("drop_move", ["deleted"] * 9)]
        for name, value in faults:
            with self.subTest(fault=name, value=value):
                setattr(self.fake, name, value)
                self.assertEqual(self.go("list", week)[0], "failed")
                setattr(self.fake, name, [] if name == "drop_move" else None)
                self.assertTrue(self.recovers())
                self.assertEqual(self.fake.keys("sanguity"), had)
        state, said, got = self.go("list", week + 60)
        self.assertEqual((state, got["lease"], got["envelope"]), ("done", False, "sanguity-keys-1.sge"))
        self.assertEqual(self.envelopes(), {"sanguity-keys-1.sge": True})   # (the one before goes once the new one opens)
        self.assertTrue(self.recovers())

    def test_an_envelope_half_renamed_is_known_as_ours(self):
        self.backup()
        self.go("upload")
        self.fake.drop_move = ["half"] * 9
        self.assertEqual(self.go("list", 4 * 86400)[0], "failed")
        self.fake.drop_move = []
        self.assertEqual(self.envelopes(), {"sanguity-keys.sge": True, "sanguity-keys-1.sge": False})
        self.assertTrue(self.recovers())
        state, _, got = self.go("list", 4 * 86400 + 60)
        self.assertEqual((state, got["lease"], got["envelope"]), ("done", False, "sanguity-keys-2.sge"))
        self.assertEqual(self.envelopes(), {"sanguity-keys-2.sge": True})

    def test_another_installs_envelope_under_the_number_we_were_to_use(self):
        """(two installs on one folder) Both take the next number: the other's stays, holds the lease, and is never deleted."""
        self.backup()
        self.go("upload")
        theirs = offsite.seal_envelope(bytes(range(16, 32)), [b"x" * 32], "f" * 32, self.now)
        was = self.fake._put

        def meanwhile(handler, path):   # (theirs lands between our list and our rename)
            out = was(handler, path)
            self.fake.items.setdefault(fakewebdav.ROOT_PATH + "/sanguity/sanguity-keys-1.sge",
                                       {"data": theirs, "at": self.now + 4 * 86400})
            return out
        self.fake._put = meanwhile
        state, said, _ = self.go("list", 4 * 86400)
        self.fake._put = was
        self.assertEqual((state, said), ("failed", E.TAKEN))
        state, _, got = self.go("list", 4 * 86400 + 60)
        self.assertEqual((state, got["lease"], got["envelope"]), ("done", True, "sanguity-keys-2.sge"))
        self.assertEqual(self.fake.stored("sanguity/sanguity-keys-1.sge"), theirs)

    def test_a_new_phrases_envelope_cut_short_or_half_renamed(self):
        self.backup()
        self.go("upload")
        new = {"params": {"entropy": bytes(range(16, 32))}}
        self.fake.drop_move = ["half"] * 9
        self.assertEqual(self.go("rekey", 60, **new)[0], "failed")
        self.fake.drop_move = []
        self.assertTrue(self.recovers())   # (the phrase kept is still the one before)
        self.assertEqual(offsite.recovery_entropy(self.db), P1)
        state, _, got = self.go("list", 120)
        self.assertEqual((state, got["lease"]), ("done", False))
        state, _, got = self.go("rekey", 180, **new)
        self.assertEqual((state, got["lease"], self.envelopes()), ("done", False, {got["envelope"]: False}))

    def test_a_copy_sent_again_and_cut_short(self):
        name = self.backup()
        self.go("upload")
        good = self.fake.stored("sanguity/" + offsite.object_name(name))
        self.fake.cut_put = ("sanguity-", 507)
        self.assertEqual(self.go("upload", 60)[:2], ("failed", E.INSUFFICIENT_STORAGE))
        self.fake.cut_put = None
        self.assertEqual(self.fake.stored("sanguity/" + offsite.object_name(name)), good)
        newer = self.backup()
        self.fake.cut_put = ("sanguity-", 0)
        self.assertEqual(self.go("upload", 120)[0], "failed")
        self.fake.cut_put = None
        self.assertEqual([k for k in self.fake.keys("sanguity") if "-keys" not in k], [offsite.object_name(name)])
        self.assertNotIn(newer, [r["name"] for r in self.db.execute("SELECT name FROM offsite_copies")])

    def test_a_copy_listed_with_another_size_isnt_good(self):
        first = self.backup()
        self.go("upload")
        second = self.backup()
        self.go("upload", 60)
        whole = self.fake.stored("sanguity/" + offsite.object_name(second))
        self.fake.put_object("sanguity/" + offsite.object_name(second), whole[:len(whole) // 2])
        self.assertEqual(self.go("list", 120)[0], "done")
        rows = {r["name"]: (r["state"], r["check_ok"]) for r in self.db.execute("SELECT * FROM offsite_copies")}
        self.assertEqual(rows, {first: ("present", None), second: ("present", 0)})
        st = offsite_jobs.status(self.db, self.now + 120)
        self.assertEqual((st["state"], st["warnings"]), ("failed", [
            "1 off-site copy didn't pass a check, or is listed at another size than was sent. Check it again to see why; the newest "
            "can be sent again."]))
        # it never takes the good one's place in what's kept, and can be deleted by hand
        self.set(keepDaily=1, keepWeekly=0, keepMonthly=0)
        self.assertEqual(self.go("prune", 180)[2]["deleted"], 0)
        self.assertEqual(self.go("prune", 240, name=second)[0], "done")
        self.assertEqual([k for k in self.fake.keys("sanguity") if "-keys" not in k], [offsite.object_name(first)])
        self.assertEqual(offsite_jobs.status(self.db, self.now + 240)["warnings"], [])

    def test_a_partial_list_marks_and_writes_nothing(self):
        name = self.backup()
        self.go("upload")
        theirs = offsite.seal_envelope(bytes(range(16, 32)), [b"x" * 32], "f" * 32, self.now)
        self.fake.put_object("sanguity/sanguity-keys-7.sge", theirs)
        before = {k: v["data"] for k, v in self.fake.items.items()}
        for how in ("empty", "folder-507", "tail-507", "child-403"):
            with self.subTest(how=how):
                self.fake.list_as = how
                self.assertEqual(self.go("list", 60)[:2], ("failed", E.LIST_INCOMPLETE))
                self.assertEqual({k: v["data"] for k, v in self.fake.items.items()}, before)
                self.assertEqual([tuple(r) for r in self.db.execute("SELECT name, state FROM offsite_copies")], [(name, "present")])

    def test_a_strays_refused_entry_stops_nothing(self):
        first = self.backup()
        self.go("upload")
        self.fake.put_object("sanguity/notes.txt", b"theirs")
        self.fake.refused_entries = ("notes.txt",)
        self.assertEqual(self.go("list", 60)[0], "done")
        self.assertEqual(offsite_jobs.status(self.db, self.now + 60)["warnings"], [])
        # another install's file on its way, locked by the server just now, stops nothing either: nothing is decided by it
        moving = "sanguity-sending-0123456789ab-0123456789abcdef.sge"
        self.fake.put_object("sanguity/" + moving, b"theirs")
        self.fake.refused_entries = ("notes.txt", moving)
        self.assertEqual(self.go("list", 90)[0], "done")
        self.assertEqual(offsite_jobs.status(self.db, self.now + 90)["warnings"], [])
        # one of ours refused stops a run, but recovering brings back the others
        second = self.backup()
        self.go("upload", 120)
        self.fake.refused_entries = (offsite.object_name(second),)
        self.assertEqual(self.go("list", 180)[:2], ("failed", E.LIST_INCOMPLETE))
        tgt = offsite_recover.target({"kind": "webdav", "endpoint": self.fake.url, "prefix": "sanguity", "user": USER},
                                     user=USER, secret=PASSWORD)
        self.assertEqual([c["name"] for c in offsite_recover.copies(tgt.list())], [first])

    def test_a_list_that_keeps_being_refused_is_said(self):
        warn = offsite_jobs.Warn.NOT_LISTED.format
        self.backup()
        self.go("upload")
        self.fake.list_as = "child-403"
        for day in range(1, 5):
            self.go("list", day * 86400)
            self.assertEqual(self.go("upload", day * 86400 + 60)[:2], ("done", offsite_jobs.Refused.LISTED_NOT))
        now = self.now + 4 * 86400 + 60
        st = offsite_jobs.status(self.db, now)
        self.assertEqual((st["state"], st["warnings"]), ("failed", [warn(message=E.LIST_INCOMPLETE)]))
        self.assertTrue(offsite_jobs.late(self.db, now))
        # a list cut off by a restart, or asked for as copies were turned off, says nothing of the folder
        self.fake.list_as = None
        self.assertEqual(self.go("list", 5 * 86400)[0], "done")
        self.assertEqual(offsite_jobs.status(self.db, now)["warnings"], [])
        for said in (offsite_jobs.Refused.INTERRUPTED, offsite_jobs.Refused.OFF, E.STOPPED):
            self.db.execute("""INSERT INTO offsite_runs(kind, origin, state, message, created_name, created, finished)
                               VALUES('list', 'schedule', 'failed', ?, 'test', ?, ?)""", (said, now, now))
            self.assertEqual(offsite_jobs.status(self.db, now)["warnings"], [], said)
        # an upload that listed the folder since counts too
        self.fake.list_as = "empty"
        self.go("list", 6 * 86400)
        self.fake.list_as = None
        self.assertEqual(offsite_jobs.status(self.db, now)["warnings"], [warn(message=E.LIST_INCOMPLETE)])
        self.go("upload", 6 * 86400 + 60)
        now = self.now + 6 * 86400 + 60   # (looked at once it's sent: a copy sent later than "now" is one noted by a clock ahead; owner OK 2026-12-24)
        self.assertEqual(offsite_jobs.status(self.db, now)["warnings"], [])

    def test_a_server_without_dates_never_holds_or_frees_the_lease_by_a_guess(self):
        self.backup()
        self.go("upload")
        old = offsite.seal_envelope(bytes(range(16, 32)), [b"x" * 32], "f" * 32, self.now)
        self.fake.put_object("sanguity/sanguity-keys-7.sge", old, at=self.now - 400 * 86400)
        self.assertEqual(self.go("list", 60)[2]["lease"], False)
        self.fake.no_dates = True
        self.assertEqual(self.go("list", 120)[:2], ("failed", E.NO_DATE))

    def test_an_s3_lock_noted_before_holds_nothing_here(self):
        offsite.note_lock(self.db, 30, self.now + 30 * 86400, self.now)
        name = self.backup()
        self.go("upload")
        self.assertEqual(self.go("prune", 60, name=name)[0], "done")
        self.go("upload", 120)
        temp = offsite_webdav.Target(net.Permit(PURPOSE, {self.fake.host}), self.fake.url, "sanguity", USER, PASSWORD,
                                     owner=offsite.install_uid(self.db))._temp_name()
        self.fake.put_object("sanguity/" + temp, b"an envelope a stop left half sent")
        state, _, got = self.go("prune", 180, params={"all": True})
        self.assertEqual((state, got["deleted"], got["locked"], got["envelopes_left"]), ("done", 1, 0, 0))
        self.assertEqual(self.fake.keys("sanguity"), [])
        self.assertEqual(offsite.lock_most(self.db)["days"], 30)   # (still there for a return to S3)

    def test_a_stop_between_the_upload_and_the_rename(self):
        """A kill there leaves the file under its temporary name: never listed as a copy, and gone before the next one is sent."""
        name = self.backup()
        self.fake.drop_move = ["before"] * 9
        self.fake.fail("DELETE", 503, times=9)   # (the app is gone: nothing tidies up after it)
        self.assertEqual(self.go("upload")[0], "failed")
        self.fake.drop_move, self.fake.faults = [], []
        left = self.fake.keys("sanguity")
        self.assertEqual((len(left), bool(offsite_webdav.TEMP.fullmatch(left[0]))), (1, True))
        self.assertEqual(self.go("list", 60)[2]["copies"], 0)
        self.assertEqual(self.go("upload", 120)[0], "done")
        self.assertEqual(self.fake.keys("sanguity"), sorted([offsite.object_name(name), "sanguity-keys.sge"]))

    def test_the_kept_password_after_off_and_for_another_place(self):
        place = {"kind": "webdav", "endpoint": self.fake.url, "region": "", "bucket": "", "prefix": "sanguity",
                 "addressing": "path", "user": USER}
        kept = {"password": PASSWORD}
        self.assertEqual(offsite_jobs.view(self.db)["secret_kind"], "webdav")
        self.set(kind="off")
        self.assertEqual(offsite_jobs.sign_in_for(self.db, place, None), kept)
        self.assertEqual(offsite_jobs.view(self.db)["secret_kind"], "webdav")
        for change in ({"endpoint": self.fake.url + "/x"}, {"user": "robin"}):
            with self.subTest(change=change), self.assertRaises(offsite_jobs.Refused) as cm:
                offsite_jobs.sign_in_for(self.db, {**place, **change}, None)
            self.assertEqual(str(cm.exception), offsite_jobs.Refused.NEW_PASSWORD)
        offsite.set_storage_secret(self.db, {"access_key_id": "zq7", "secret": "zq7"})
        self.assertEqual(offsite_jobs.view(self.db)["secret_kind"], "s3")
        with self.assertRaises(offsite_jobs.Refused) as cm:
            offsite_jobs.sign_in_for(self.db, place, None)
        self.assertEqual(str(cm.exception), offsite_jobs.Refused.NEW_PASSWORD)
        offsite.set_storage_secret(self.db, None)
        self.assertIsNone(offsite_jobs.view(self.db)["secret_kind"])


class PageWords(WithFake):
    """The field the server names with each of WebDAV's sentences, for the page."""

    def test_a_refusal_s_field(self):
        said = {offsite_jobs.Refused.NEW_PASSWORD: "password", E.UNAUTHORIZED: "password", offsite.BAD_PASSWORD: "password",
                settings.OFFSITE_ADDRESS_WEBDAV: "endpoint", E.BAD_ADDRESS: "endpoint", E.BAD_NAME: "prefix",
                E.NO_MOVE.format(status=405): None, E.NO_DATE: None, E.LIST_INCOMPLETE: None}
        db = dbm.connect()
        self.addCleanup(db.close)
        place = {"kind": "webdav", "endpoint": self.fake.url, "prefix": "sanguity", "user": USER, "password": PASSWORD}
        with TestClient(main.app, base_url="http://testserver") as c:
            offsite_jobs.stop()
            offsite_jobs._stop.clear()
            uid = accounts.create(db, "wdfieldadmin", password=ADMIN_PW, is_admin=True)[0]
            self.addCleanup(lambda: db.execute("DELETE FROM users WHERE id=?", (uid,)))
            self.addCleanup(lambda: db.execute("DELETE FROM sessions WHERE user_id=?", (uid,)))
            self.assertEqual(c.post("/api/login", json={"username": "wdfieldadmin", "password": ADMIN_PW}, headers=H).status_code, 200)

            def ask(**over):
                """(the sentence, the field) of the answer: a refusal's, or a Test connection's failed step."""
                r = c.post("/api/offsite/test", json={**place, **over}, headers=H)
                got = r.json()
                return (got["steps"][-1]["said"] if r.status_code == 200 else got["detail"]), got.get("field")
            answers = [ask(password=""), ask(password="zq7-wrong-password"), ask(password="a\nb"),
                       ask(endpoint="ftp://zq7-typed"), ask(endpoint="sftp://nas.lan")]
            self.fake.refuse_move = 405
            answers.append(ask())
            self.fake.refuse_move, self.fake.no_dates = None, True
            answers.append(ask())
            self.fake.no_dates, self.fake.list_as = False, "empty"
            answers.append(ask())
        # a folder name the setting takes is one the target takes, so no route says this one: at the target
        with self.assertRaises(E) as cm:
            make(self.fake, prefix="sanguity/..")
        answers.append((cm.exception.said, cm.exception.field))
        self.assertEqual(dict(answers), said)


if __name__ == "__main__":
    unittest.main()
