#!/usr/bin/env python3
"""Off-site backups (#156), slice 7: the WebDAV target (server/offsite_webdav.py), its wiring in offsite_jobs.py,
routes_offsite.py and offsite_recover.py, against an in-process fake WebDAV server (tests/fakewebdav.py) on 127.0.0.1
only reached through server/net.py. Fictional passwords and fictional data only.

  python3 tests/test_offsite_webdav.py
"""
import atexit, contextlib, hashlib, io, json, logging, os, shutil, stat, subprocess, sys, tempfile, time, unittest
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
        with mock.patch.object(net, "resolve", return_value=["93.184.215.14"]):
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
                self.assertEqual(cm.exception.said, E.NOT_WEBDAV)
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

        self.fake.drop_put_next = True
        self.fake.requests.clear()
        with mock.patch.object(offsite_webdav, "TRIES", 1):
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

        bad_list = (
            b'<?xml version="1.0" encoding="utf-8"?><d:multistatus xmlns:d="DAV:">'
            b'<d:response><d:href>http://[::1/bad</d:href>'
            b'<d:propstat><d:prop><d:getcontentlength>5</d:getcontentlength></d:prop>'
            b'<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>'
            b'<d:response><d:href>http://other.example.test/remote.php/dav/files/alice/sanguity/evil.sge</d:href>'
            b'<d:propstat><d:prop><d:getcontentlength>5</d:getcontentlength></d:prop>'
            b'<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>'
            b'<d:response><d:href>/remote.php/dav/files/alice/sanguity/..</d:href>'
            b'<d:propstat><d:prop><d:getcontentlength>5</d:getcontentlength></d:prop>'
            b'<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>'
            b'<d:response><d:href>/remote.php/dav/files/alice/sanguity/bad%0aname.sge</d:href>'
            b'<d:propstat><d:prop><d:getcontentlength>5</d:getcontentlength></d:prop>'
            b'<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>'
            b'<d:response><d:href>/remote.php/dav/files/alice/sanguity/denied.sge</d:href>'
            b'<d:status>HTTP/1.1 403 Forbidden</d:status>'
            b'<d:propstat><d:prop><d:getcontentlength>5</d:getcontentlength></d:prop>'
            b'<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>'
            b'<d:response><d:href>/remote.php/dav/files/alice/sanguity/good.sge</d:href>'
            b'<d:propstat><d:prop><d:getcontentlength>7</d:getcontentlength></d:prop>'
            b'<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>'
            b'</d:multistatus>'
        )
        with mock.patch.object(t, "_request", return_value=(207, {}, bad_list)):
            self.assertEqual([x["name"] for x in t.list()], ["good.sge"])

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
        with mock.patch.object(offsite, "note_lock") as note_lock:
            rid = offsite_jobs.submit(self.db, "upload", actor="test")
            offsite_jobs.run(rid)
            note_lock.assert_not_called()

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


if __name__ == "__main__":
    unittest.main()
