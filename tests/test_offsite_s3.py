#!/usr/bin/env python3
"""Off-site backups (#156), slice 3: the S3 target (server/offsite_s3.py), against a fake S3 (tests/fakes3.py) on
127.0.0.1 only. SigV4 signing pinned by AWS's own published examples and by this slice's vectors, computed apart from
this code, with the fake's own signing pinned to the same; that the secret key is never sent; the address, the bucket
and the region as an S3 storage takes them; http:// only to a local address, connected to the address checked; each
object request through net.py's gateway under the off-site permit; listings whole or not at all; downloads checked for
size and cut short; each S3 error code its own sentence, and nothing the storage says ever kept; retries; multipart
uploads with each part's hash signed and checked; object lock; the speed limit; Test connection; stale uploads aborted.
Fictional keys and fictional data only.

  python3 tests/test_offsite_s3.py
"""
import ast, contextlib, hashlib, http.client, json, os, re, stat, sys, tempfile, time, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-offsite-s3-test-")
os.environ.update(SANGUITY_DATA=os.path.join(TMP, "data"), SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_BACKUPS=os.path.join(TMP, "backups"))
for d in ("data", "keys", "backups"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from server import db as dbm, net, offsite_s3, settings   # noqa: E402
from tests import fakes3, netguard   # noqa: E402

EMPTY = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
AWS_KEY, AWS_SECRET = "AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
AWS_WHEN, AWS_DATE, AWS_HOST = 1369353600, "20130524T000000Z", "examplebucket.s3.amazonaws.com"   # 2013-05-24T00:00:00Z
KEY_ID, SECRET = fakes3.ACCESS_KEY_ID, fakes3.SECRET
WHEN, DATE = 1796958000, "20261211T030000Z"   # 2026-12-11T03:00:00Z
WELCOME = b"Welcome to Amazon S3."

# AWS's examples ("Signature Calculations for the Authorization Header: Transferring Payload in a Single Chunk"):
# (method, path, query, the headers besides host, x-amz-date and x-amz-content-sha256, payload hash, signed headers,
# canonical request's SHA-256, signature)
AWS = {
    "V-A1": ("GET", "/test.txt", {}, {"range": "bytes=0-9"}, EMPTY, "host;range;x-amz-content-sha256;x-amz-date",
             "7344ae5b7ee6c3e7e6b0fe0640412a37625d1fbfff95c48bbb2dc43964946972",
             "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"),
    "V-A2": ("PUT", "/test$file.text", {}, {"date": "Fri, 24 May 2013 00:00:00 GMT",
                                             "x-amz-storage-class": "REDUCED_REDUNDANCY"},
             hashlib.sha256(WELCOME).hexdigest(), "date;host;x-amz-content-sha256;x-amz-date;x-amz-storage-class",
             "9e0e90d9c76de8fa5b200d8c849cd5b8dc7a3be3951ddb7f6a76b4158342019d",
             "98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd"),
    "V-A3": ("GET", "/", {"lifecycle": ""}, {}, EMPTY, "host;x-amz-content-sha256;x-amz-date",
             "9766c798316ff2757b517bc739a67f6213b4ab36dd5da2f94eaebf79c77395ca",
             "fea454ca298b7da1c68078a5d1bdbfbbe0d65c699e0f91ac7a200a0136783543"),
    "V-A4": ("GET", "/", {"max-keys": "2", "prefix": "J"}, {}, EMPTY, "host;x-amz-content-sha256;x-amz-date",
             "df57d21db20da04d7fa30298dd4488ba3a2b47ca3a489c74750e0f1e7df1b9b7",
             "34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7"),
}
SEALED = b"Zq7 fictional sealed bytes"
V_S5 = ("PUT", "127.0.0.1:9000", "/my-sanguity/sanguity/sanguity-backup-20261211-030000.tar.gz.sge", {},
        {"content-md5": "iNvwolpoHinaHFsxS0q9RA==", "x-amz-object-lock-mode": "COMPLIANCE",
         "x-amz-object-lock-retain-until-date": "2027-01-10T03:00:00Z"},
        "4a584b17b8d80b586f2d54d1e3083b162cc3cf80b4d6bedff5ad065d183dfb94", "us-west-004")
V_S5_SIGNED = ("content-md5;host;x-amz-content-sha256;x-amz-date;x-amz-object-lock-mode;"
               "x-amz-object-lock-retain-until-date")
V_S5_SIG = "dcb9f29676b13a1115a4742b9627831b0d82bea8b2830e4e4e62afd94ab00f22"
V_S6 = ("GET", "127.0.0.1:9000", "/my-sanguity", {"list-type": "2", "prefix": "sanguity/",
                                                  "continuation-token": "zq7/token=="}, {}, EMPTY, "us-west-004")
V_S6_SIG = "654df142677cfabc3ed14c254a466fb3ed89e17a556155875f78c7ca66f080a9"
V_S7 = ("PUT", "my-sanguity.s3.example.test", "/sanguity/sanguity-backup-20261211-030000.tar.gz.sge",
        {"partNumber": "2", "uploadId": "zq7-upload+1"}, {"content-md5": "2KcxV84QzZSpHCB5/JqSyA=="},
        "991204fba2b6216d476282d375ab88d20e6108d109aecded97ef424ddd114706", "auto")
V_S7_SIG = "013bf54956339f92374d00651c39b10a06ed9014747fe3d8dca2519f0d1ff33b"


def setUpModule():
    dbm.init()
    netguard.install()


def tearDownModule():
    netguard.uninstall()
    netguard.check()


def signed_by(authorization):
    return authorization.split("Signature=")[1]


class Signing(unittest.TestCase):
    """SigV4 (offsite_s3.sign): AWS's published S3 examples, this slice's own vectors, the fake's signing pinned to the
    same, what is and isn't signed, and that the secret key itself is never sent."""

    def aws(self, name):
        method, path, query, extra, payload, signed, canonical, sig = AWS[name]
        headers = {"host": AWS_HOST, "x-amz-date": AWS_DATE, "x-amz-content-sha256": payload, **extra}
        return method, path, query, extra, headers, payload, signed, canonical, sig

    def test_aws_s3_examples(self):
        for name in AWS:
            with self.subTest(name):
                method, path, query, extra, headers, payload, signed, canonical, sig = self.aws(name)
                got = offsite_s3.canonical_request(method, path, query, headers, payload)
                self.assertEqual(hashlib.sha256(got.encode()).hexdigest(), canonical)
                out = offsite_s3.sign(method, AWS_HOST, path, query, extra, payload, AWS_KEY, AWS_SECRET, "us-east-1",
                                      AWS_WHEN)
                self.assertEqual(out["authorization"],
                                 f"AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request, "
                                 f"SignedHeaders={signed}, Signature={sig}")
                self.assertEqual((out["host"], out["x-amz-date"], out["x-amz-content-sha256"]), (AWS_HOST, AWS_DATE, payload))

    def test_this_slice_s_vectors(self):
        method, host, path, query, headers, payload, region = V_S5
        self.assertEqual(hashlib.sha256(SEALED).hexdigest(), payload)
        out = offsite_s3.sign(method, host, path, query, headers, payload, KEY_ID, SECRET, region, WHEN)
        self.assertEqual(out["authorization"],
                         "AWS4-HMAC-SHA256 Credential=ZQ7FICTIONALKEYID000/20261211/us-west-004/s3/aws4_request, "
                         f"SignedHeaders={V_S5_SIGNED}, Signature={V_S5_SIG}")
        canonical = offsite_s3.canonical_request(method, path, query, {**headers, "host": host, "x-amz-date": DATE,
                                                                        "x-amz-content-sha256": payload}, payload)
        self.assertEqual(hashlib.sha256(canonical.encode()).hexdigest(),
                         "326642759d3550c9ca09c8eb49184aeb314feb4eca705a7a28c0fef67d1ee66a")
        self.assertEqual(offsite_s3.signing_key(SECRET, "20261211", "us-west-004").hex(),
                         "41fe7bc1fe9ff679780abd20d5988652edc72f728f907358f89c19aa2584fd6e")
        for (method, host, path, query, headers, payload, region), sig in ((V_S6, V_S6_SIG), (V_S7, V_S7_SIG)):
            with self.subTest(path=path):
                out = offsite_s3.sign(method, host, path, query, headers, payload, KEY_ID, SECRET, region, WHEN)
                self.assertEqual(signed_by(out["authorization"]), sig)
        self.assertEqual(offsite_s3.canonical_query(V_S6[3]), "continuation-token=zq7%2Ftoken%3D%3D&list-type=2&prefix=sanguity%2F")
        self.assertEqual(offsite_s3.canonical_query(V_S7[3]), "partNumber=2&uploadId=zq7-upload%2B1")

    def test_the_fake_signs_alike(self):
        """tests/fakes3.signature, written apart from AWS's description and importing nothing from server/, gives the
        same signature for all seven vectors: the fake's own check is pinned too."""
        for name in AWS:
            method, path, query, extra, headers, payload, signed, canonical, sig = self.aws(name)
            self.assertEqual(fakes3.signature(AWS_SECRET, "us-east-1", method, path, query, headers, payload, AWS_DATE),
                             sig, name)
        for (method, host, path, query, headers, payload, region), sig in ((V_S5, V_S5_SIG), (V_S6, V_S6_SIG),
                                                                            (V_S7, V_S7_SIG)):
            every = {**headers, "host": host, "x-amz-date": DATE, "x-amz-content-sha256": payload}
            self.assertEqual(fakes3.signature(SECRET, region, method, path, query, every, payload, DATE), sig, path)
        with open(os.path.join(ROOT, "tests", "fakes3.py"), encoding="utf-8") as f:
            self.assertNotRegex(f.read(), r"(?m)^\s*(from server|import server|from \.)")

    def test_what_is_signed(self):
        args = ("PUT", "127.0.0.1:9000", "/my-sanguity/x.sge", {})
        for payload in ("UNSIGNED-PAYLOAD", "STREAMING-AWS4-HMAC-SHA256-PAYLOAD", EMPTY.upper(), EMPTY[:-1], EMPTY + "0"):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                offsite_s3.sign(*args, {}, payload, KEY_ID, SECRET, "us-west-004", WHEN)
        for bad in ("a\r\nx-amz-acl: public-read", "a\nb", "a\rb"):
            with self.subTest(header=bad), self.assertRaises(ValueError):
                offsite_s3.sign(*args, {"content-md5": bad}, EMPTY, KEY_ID, SECRET, "us-west-004", WHEN)
            with self.subTest(key_id=bad), self.assertRaises(ValueError):
                offsite_s3.sign(*args, {}, EMPTY, bad, SECRET, "us-west-004", WHEN)
        out = offsite_s3.sign(*args, {"content-md5": "x"}, EMPTY, KEY_ID, SECRET, "us-west-004", WHEN)
        signed = out["authorization"].split("SignedHeaders=")[1].split(",")[0].split(";")
        self.assertLessEqual({"host", "x-amz-content-sha256", "x-amz-date"}, set(signed))
        self.assertEqual(signed, sorted(signed))
        self.assertEqual(offsite_s3.canonical_query({"uploads": ""}), "uploads=")
        self.assertEqual(offsite_s3.canonical_path("/a b/ü"), "/a%20b/%C3%BC")
        self.assertEqual(offsite_s3.canonical_path("/"), "/")

    def test_the_secret_is_never_sent(self):
        method, host, path, query, headers, payload, region = V_S5
        out = offsite_s3.sign(method, host, path, query, headers, payload, KEY_ID, SECRET, region, WHEN)
        for v in out.values():
            self.assertNotIn(SECRET, v)
            self.assertNotIn("AWS4" + SECRET, v)
        self.assertIn(KEY_ID, out["authorization"])


E = offsite_s3.S3Error
PURPOSE = "Off-site backups"   # outside.OFFSITE (Task 4), the permit's purpose


def make(fake=None, permit=None, **kw):
    """A Target at fake (path addressing, folder sanguity), its permit allowing fake's host alone; its waits recorded
    in .waits instead of slept, and each contact the permit records in .contacts."""
    contacts, waits = [], []
    endpoint = kw.pop("endpoint", fake.url if fake else "https://s3.example.test")
    if permit is None:
        hosts = kw.pop("hosts", None)
        permit = net.Permit(PURPOSE, hosts if hosts is not None else {net.host_of(endpoint)},
                            lambda host, purpose: contacts.append((host, purpose)))
    args = dict(endpoint=endpoint, bucket=fakes3.BUCKET, prefix="sanguity", region=fakes3.REGION, addressing="path",
                access_key_id=KEY_ID, secret=SECRET, sleep=waits.append)
    args.update(kw)
    t = offsite_s3.Target(permit, **args)
    t.contacts, t.waits = contacts, waits
    return t


class WithFake(unittest.TestCase):
    """A fake S3 of its own for each test."""
    lock, page = False, 1000

    def setUp(self):
        self.fake = fakes3.FakeS3(lock=self.lock, page=self.page)
        self.fake.start()
        self.addCleanup(self.fake.stop)
        self.dir = tempfile.mkdtemp(dir=TMP)

    def file(self, name, data):
        path = os.path.join(self.dir, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def stored(self, key):
        return self.fake.objects[fakes3.BUCKET][key]["data"]


def fictional(n, seed=b"zq7"):
    """n fictional bytes, the same for the same seed."""
    out, i = bytearray(), 0
    while len(out) < n:
        out += hashlib.sha256(seed + i.to_bytes(8, "big")).digest()
        i += 1
    return bytes(out[:n])


class Dates(unittest.TestCase):
    def test_a_time_past_the_calendar_isn_t_a_time(self):
        self.assertEqual(offsite_s3._when("2026-12-01T10:00:00.000Z"), 1796119200)
        for bad in ("9999-12-31T23:59:59-23:59", "0001-01-01T00:00:00+23:59", "1970-01-01T00:00:00Z", "x"):
            self.assertIsNone(offsite_s3._when(bad), bad)


class Nesting(unittest.TestCase):
    def test_an_answer_nested_deeper_than_any_real_one_is_unreadable(self):
        deep = lambda n: b"<a>" * n + b"x" + b"</a>" * n   # noqa: E731
        self.assertEqual(offsite_s3._xml(deep(offsite_s3.XML_DEEPEST))[-1][1], "")
        with self.assertRaises(offsite_s3._Unreadable):
            offsite_s3._xml(deep(offsite_s3.XML_DEEPEST + 1))
        with self.assertRaises(offsite_s3._Unreadable):
            offsite_s3._xml(deep(20000))


class Address(unittest.TestCase):
    """What a Target takes, refused before any request: the bucket's name, the address, the addressing, the region,
    the sign-in."""

    def said(self, sentence, **kw):
        with self.assertRaises(E) as cm:
            make(**kw)
        self.assertEqual(str(cm.exception), sentence)
        self.assertEqual(cm.exception.said, sentence)

    def test_bucket_names(self):
        for ok in ("my-sanguity", "a.b-c", "abc", "a" * 63):
            make(bucket=ok)
        for bad in ("ab", "A-bucket", "-ab", "ab-", "a..b", "192.168.1.20", "a" * 64, "my_bucket", "my-sanguity\n", ""):
            with self.subTest(bad=bad):
                self.said(E.BUCKET_NAME, bucket=bad)

    def test_virtual_host_with_dots_over_https_refused(self):
        self.said(E.VIRTUAL_DOTS, bucket="a.b-c", addressing="virtual")
        make(bucket="a.b-c", addressing="path")
        make(bucket="a.b-c", addressing="virtual", endpoint="http://nas.lan:9000")   # (no certificate to match)

    def test_an_address_with_a_folder_refused(self):
        for bad in ("https://s3.example.test/foo", "https://s3.example.test/my-sanguity/", "https://s3.example.test?x=1",
                    "https://key:secret@s3.example.test", "ftp://s3.example.test", "s3.example.test", ""):
            with self.subTest(bad=bad):
                self.said(E.ADDRESS_FOLDER, endpoint=bad)
        make(endpoint="https://s3.example.test/")
        make(endpoint="https://s3.example.test")

    def test_region_defaults_to_us_east_1(self):
        self.assertEqual(make(region="").region, "us-east-1")
        self.assertEqual(make(region="auto").region, "auto")

    def test_the_url_and_host_each_addressing_gives(self):
        self.assertEqual(make().address("x.sge"), ("/my-sanguity/sanguity/x.sge", "s3.example.test"))
        self.assertEqual(make(addressing="virtual").address("x.sge"), ("/sanguity/x.sge", "my-sanguity.s3.example.test"))
        self.assertEqual(make(prefix="").address("x.sge"), ("/my-sanguity/x.sge", "s3.example.test"))
        self.assertEqual(make(prefix="home/sanguity").address("x.sge"), ("/my-sanguity/home/sanguity/x.sge", "s3.example.test"))
        self.assertEqual(make(endpoint="http://127.0.0.1:9000").address(None), ("/my-sanguity", "127.0.0.1:9000"))
        self.assertEqual(make(addressing="virtual").address(None), ("/", "my-sanguity.s3.example.test"))

    def test_no_sign_in_refused_before_any_request(self):
        fake = fakes3.FakeS3()
        fake.start()
        self.addCleanup(fake.stop)
        for kw in ({"access_key_id": ""}, {"secret": ""}, {"access_key_id": "", "secret": ""}):
            with self.subTest(**kw):
                self.said(E.NO_SIGN_IN, fake=fake, **kw)
        self.assertEqual(fake.requests, [])


class Local(WithFake):
    """http:// only to the local network: a name's every address checked, and the request connected to the address
    checked, never looked up again; https:// never pinned (net.py checks its certificate for the name)."""

    def test_http_to_a_local_name_is_pinned_to_its_checked_address(self):
        endpoint = f"http://nas.lan:{self.fake.port}"
        with mock.patch.object(net, "resolve", return_value=["127.0.0.1"]) as resolve:   # weakened: no DNS in tests; the name's address is the fake's
            t = make(endpoint=endpoint, addressing="virtual", hosts={f"my-sanguity.nas.lan:{self.fake.port}"})
            t.write("a.sge", b"zq7 fictional")
        self.assertEqual(resolve.call_args.args[1], f"http://my-sanguity.nas.lan:{self.fake.port}/")
        self.assertEqual(self.fake.host_headers, [f"my-sanguity.nas.lan:{self.fake.port}"])
        self.assertEqual(self.stored("sanguity/a.sge"), b"zq7 fictional")
        self.assertEqual(t.contacts, [(f"my-sanguity.nas.lan:{self.fake.port}", PURPOSE)])

    def test_http_to_a_name_with_a_public_address_refused(self):
        for addresses in (["93.184.215.14"], ["127.0.0.1", "93.184.215.14"], []):
            with self.subTest(addresses=addresses), \
                    mock.patch.object(net, "resolve", return_value=addresses):   # weakened: no DNS in tests; a name with a public address
                with self.assertRaises(E) as cm:
                    make(endpoint=f"http://nas.lan:{self.fake.port}").write("a.sge", b"zq7")
                self.assertEqual(str(cm.exception), E.NOT_LOCAL.format(host=f"nas.lan:{self.fake.port}"))
        with self.assertRaises(E) as cm:
            make(endpoint="http://93.184.215.14:9000").write("a.sge", b"zq7")
        self.assertEqual(str(cm.exception), E.NOT_LOCAL.format(host="93.184.215.14:9000"))
        self.assertEqual(self.fake.requests, [])

    def test_https_is_never_pinned(self):
        t = make(endpoint="https://s3.example.test")
        with mock.patch.object(net, "connection", wraps=net.connection) as conn:   # weakened: the TLS path is net.py's, tested there; this asserts only the arguments
            with self.assertRaises(E):
                t.write("a.sge", b"zq7")
        self.assertEqual(conn.call_count, offsite_s3.TRIES)
        self.assertEqual(conn.call_args.args[1], "https://s3.example.test/")
        self.assertEqual((conn.call_args.kwargs["ip"], conn.call_args.kwargs["timeout"]), (None, 60))
        self.assertEqual(set(netguard.take()), {"s3.example.test"}, "looked up by net.py (and refused by the guard)")


class Objects(WithFake):
    """One object at a time: written, listed, read, put from a file, got into one, deleted."""

    def test_a_small_object_round_trip(self):
        t = make(self.fake)
        t.write("a.sge", b"zq7 fictional small")
        listed = t.list()
        self.assertEqual([(x["name"], x["size"]) for x in listed], [("a.sge", 19)])
        self.assertIsInstance(listed[0]["at"], int)
        self.assertLessEqual(abs(listed[0]["at"] - self.fake.clock()), 2)
        self.assertEqual(t.read("a.sge"), b"zq7 fictional small")
        t.delete("a.sge")
        self.assertEqual(t.list(), [])
        self.assertEqual(self.fake.keys(), [])

    def test_put_and_get_a_file(self):
        data = fictional(3 << 20)
        path = self.file("sanguity-backup-20261211-030000.tar.gz.sge", data)
        t = make(self.fake)
        seen = []
        t.put("sanguity-backup-20261211-030000.tar.gz.sge", path, hashlib.sha256(data).hexdigest(),
              progress=lambda d, n: seen.append((d, n)))
        self.assertEqual(self.stored("sanguity/sanguity-backup-20261211-030000.tar.gz.sge"), data)
        self.assertEqual(seen[-1], (len(data), len(data)))
        into = os.path.join(self.dir, "back.sge")
        self.assertEqual(t.get("sanguity-backup-20261211-030000.tar.gz.sge", into, most=len(data)), len(data))
        with open(into, "rb") as f:
            self.assertEqual(f.read(), data)
        self.assertEqual(stat.S_IMODE(os.stat(into).st_mode), 0o600)
        with self.assertRaises(FileExistsError):   # made new: never over a file already there
            t.get("sanguity-backup-20261211-030000.tar.gz.sge", into, most=len(data))

    def test_the_body_s_hash_is_signed_and_checked(self):
        t = make(self.fake)
        lie = offsite_s3._digests(b"something else")
        with mock.patch.object(offsite_s3, "_digests", return_value=lie):   # weakened: the only way to send a body other than the one signed
            with self.assertRaises(E) as cm:
                t.write("a.sge", b"zq7 fictional")
        self.assertEqual(str(cm.exception), E.CHANGED_ON_THE_WAY)
        self.assertEqual([r[3] for r in self.fake.requests], [400], "refused, and not tried again")
        self.assertEqual(self.fake.keys(), [])

    def test_a_listing_across_pages(self):
        self.fake.page = 2
        for i in range(5):
            self.fake.put_object(f"sanguity/{i}.sge", b"zq7" * i)
        got = make(self.fake).list()
        self.assertEqual([(x["name"], x["size"]) for x in got], [(f"{i}.sge", 3 * i) for i in range(5)])
        lists = self.fake.seen("GET", "list")
        self.assertEqual(len(lists), 3)
        self.assertEqual([("continuation-token" in r[2], r[2]["prefix"]) for r in lists],
                         [(False, "sanguity/"), (True, "sanguity/"), (True, "sanguity/")])

    def test_a_listing_that_isn_t_whole_or_isn_t_s3_raises(self):
        self.fake.page = 2
        for i in range(3):
            self.fake.put_object(f"sanguity/{i}.sge", b"zq7")
        t = make(self.fake)
        for fault, said in ((("drop_token", True), E.LIST_INCOMPLETE), (("foreign_key", "elsewhere/x"), E.LIST_INCOMPLETE),
                            (("corrupt", {"LastModified": "yesterday"}), E.LIST_INCOMPLETE),
                            (("corrupt", {"LastModified": "2026-12-11T03:00:00"}), E.LIST_INCOMPLETE),
                            (("corrupt", {"Size": "-1"}), E.LIST_INCOMPLETE), (("corrupt", {"Size": "1e3"}), E.LIST_INCOMPLETE),
                            (("corrupt", {"Key": ""}), E.LIST_INCOMPLETE), (("doctype_next", True), E.NOT_S3)):
            with self.subTest(fault=fault):
                setattr(self.fake, *fault)
                got = None
                with self.assertRaises(E) as cm:
                    got = t.list()
                self.assertEqual(str(cm.exception), said)
                self.assertIsNone(got)
        self.assertEqual(len(t.list()), 3, "whole again")

    def test_too_many_objects_refused(self):
        self.fake.page = 1
        for i in range(3):
            self.fake.put_object(f"sanguity/{i}.sge", b"zq7")
        with mock.patch.object(offsite_s3, "LIST_PAGES_MOST", 2):   # weakened: 100 pages of 1000 objects are too slow for a unit test
            with self.assertRaises(E) as cm:
                make(self.fake).list()
        self.assertEqual(str(cm.exception), E.LIST_TOO_MANY)
        self.assertEqual(len(self.fake.seen("GET", "list")), 2, "no page past the most")

    def test_only_the_folder_s_own_objects_are_listed(self):
        for key in ("sanguity/a.sge", "sanguity/sub/x", "sanguity/", "other/x", "sanguity-elsewhere/y", "top.sge"):
            self.fake.put_object(key, b"zq7")
        self.assertEqual([x["name"] for x in make(self.fake).list()], ["a.sge"])
        self.assertEqual([x["name"] for x in make(self.fake, prefix="").list()], ["top.sge"])

    def test_a_download_cut_short(self):
        self.fake.put_object("sanguity/a.sge", fictional(1 << 20))
        self.fake.truncate_next_get = 10
        into = os.path.join(self.dir, "a.sge")
        with self.assertRaises(E) as cm:
            make(self.fake).get("a.sge", into, most=1 << 20)
        self.assertEqual(str(cm.exception), E.SHORT)
        self.assertFalse(os.path.lexists(into))

    def test_a_download_bigger_than_expected_refused(self):
        self.fake.put_object("sanguity/a.sge", fictional(4096))
        into = os.path.join(self.dir, "a.sge")
        with mock.patch.object(http.client.HTTPResponse, "read", autospec=True,
                               side_effect=http.client.HTTPResponse.read) as read:   # weakened: wraps the real read, to see that none is made
            with self.assertRaises(E) as cm:
                make(self.fake).get("a.sge", into, most=4095)
        self.assertEqual(str(cm.exception), E.WRONG_SIZE)
        self.assertEqual(read.call_count, 0, "refused on its length, before its body is read")
        self.assertFalse(os.path.lexists(into))

    def test_deleting_something_already_gone_is_fine(self):
        make(self.fake).delete("never-there.sge")
        self.assertEqual([r[3] for r in self.fake.requests], [404])

    def test_a_refused_delete_says_so(self):
        self.fake.put_object("sanguity/a.sge", b"zq7")
        self.fake.fail("DELETE", "object", 403, "AccessDenied")
        with self.assertRaises(E) as cm:
            make(self.fake).delete("a.sge")
        self.assertEqual(str(cm.exception), E.NO_DELETE)
        self.assertEqual(self.fake.keys(), ["sanguity/a.sge"])

    def test_get_of_a_missing_copy(self):
        into = os.path.join(self.dir, "a.sge")
        for call in (lambda t: t.get("a.sge", into, most=10), lambda t: t.read("a.sge")):
            with self.assertRaises(E) as cm:
                call(make(self.fake))
            self.assertEqual(str(cm.exception), E.GONE)
        self.assertFalse(os.path.lexists(into))

    def test_a_small_read_has_its_most(self):
        self.fake.put_object("sanguity/a.sge", fictional(100))
        with self.assertRaises(E) as cm:
            make(self.fake).read("a.sge", most=99)
        self.assertEqual(str(cm.exception), E.WRONG_SIZE)
        self.assertEqual(make(self.fake).read("a.sge", most=100), fictional(100))


# (code, HTTP status, the sentence): every code allow-listed
CODES = [("AccessDenied", 403, E.ACCESS_DENIED), ("InvalidAccessKeyId", 403, E.UNKNOWN_KEY),
         ("SignatureDoesNotMatch", 403, E.WRONG_SECRET), ("NoSuchBucket", 404, E.NO_BUCKET),
         ("AuthorizationHeaderMalformed", 400, E.WRONG_REGION), ("PermanentRedirect", 301, E.WRONG_REGION),
         ("RequestTimeTooSkewed", 403, E.SKEWED), ("SlowDown", 503, E.SLOW_DOWN), ("BadDigest", 400, E.CHANGED_ON_THE_WAY),
         ("XAmzContentSHA256Mismatch", 400, E.CHANGED_ON_THE_WAY), ("EntityTooLarge", 400, E.TOO_LARGE_THERE),
         ("NoSuchKey", 404, E.GONE), ("InternalError", 500, E.UNAVAILABLE.format(status=500)),
         ("ServiceUnavailable", 503, E.UNAVAILABLE.format(status=503)), ("Zq7Weird", 400, E.OTHER.format(status=400))]


class Errors(WithFake):
    """What the storage says becomes one of a fixed set of sentences, chosen by its error code; its own words never
    come back. Connection errors, 500 and 503, SlowDown, RequestTimeout and InternalError are tried 3 times."""

    def test_each_code_its_sentence(self):
        self.fake.put_object("sanguity/a.sge", b"zq7")
        for code, status, said in CODES:
            with self.subTest(code=code):
                self.fake.fail("GET", "object", status, code, times=offsite_s3.TRIES)
                t = make(self.fake)
                with self.assertRaises(E) as cm:
                    t.read("a.sge")
                self.assertEqual((str(cm.exception), cm.exception.status), (said, status))
                self.assertEqual(cm.exception.code, None if code == "Zq7Weird" else code)
                self.fake.faults.clear()
        self.assertEqual(make(self.fake).read("a.sge"), b"zq7")

    def test_the_storage_s_words_never_come_back(self):
        self.fake.message = "zq7-provider-text"
        self.fake.put_object("sanguity/a.sge", b"zq7")
        for code, status, _ in CODES:
            self.fake.fail("GET", "object", status, code, times=offsite_s3.TRIES)
            with self.assertRaises(E) as cm:
                make(self.fake).read("a.sge")
            e = cm.exception
            for text in (str(e), repr(e), *map(str, e.args), str(e.__context__), str(e.__cause__)):
                self.assertNotIn("zq7-provider-text", text)
                self.assertNotIn("RequestId", text)
            self.assertIsNone(e.__context__)
            self.fake.faults.clear()

    def test_a_hostile_or_huge_error_body(self):
        self.fake.put_object("sanguity/a.sge", b"zq7")
        for fault in ("doctype_next", "huge_next"):
            with self.subTest(fault=fault):
                self.fake.fail("GET", "object", 403, "AccessDenied")
                setattr(self.fake, fault, True)
                got = []
                real = http.client.HTTPResponse.read

                def read(resp, *a):
                    out = real(resp, *a)
                    got.append(len(out))
                    return out
                with mock.patch.object(http.client.HTTPResponse, "read", autospec=True, side_effect=read):   # weakened: wraps the real read, to count what was read
                    with self.assertRaises(E) as cm:
                        make(self.fake).read("a.sge")
                self.assertEqual(str(cm.exception), E.NOT_S3)
                self.assertLessEqual(sum(got), offsite_s3.XML_MOST + 1)

    def test_retried_then_through(self):
        self.fake.fail("PUT", "object", 503, "ServiceUnavailable", times=2)
        t = make(self.fake)
        t.write("a.sge", b"zq7")
        self.assertEqual(t.waits, [2, 8])
        self.assertEqual(self.stored("sanguity/a.sge"), b"zq7")
        self.assertEqual([r[3] for r in self.fake.requests], [503, 503, 200])

    def test_retries_end(self):
        self.fake.fail("PUT", "object", 503, "ServiceUnavailable", times=3)
        t = make(self.fake)
        with self.assertRaises(E) as cm:
            t.write("a.sge", b"zq7")
        self.assertEqual(str(cm.exception), E.UNAVAILABLE.format(status=503))
        self.assertTrue(cm.exception.retry)
        self.assertEqual(t.waits, [2, 8])
        self.assertEqual(len(self.fake.requests), 3)
        for code, status in (("SlowDown", 503), ("InternalError", 500), ("RequestTimeout", 400), ("Zq7Weird", 500)):
            self.fake.requests.clear()
            self.fake.fail("PUT", "object", status, code, times=3)
            with self.assertRaises(E):
                make(self.fake).write("a.sge", b"zq7")
            self.assertEqual(len(self.fake.requests), 3, code)

    def test_502_and_504_are_tried_again(self):
        """(off-site 4) A gateway's 502 and 504 are a storage not answering just now, as 503 is."""
        self.fake.fail("GET", "list", 502, None, times=1)
        self.fake.fail("GET", "list", 504, None, times=1)
        t = make(self.fake)
        self.assertEqual(t.list(), [])
        self.assertEqual(t.waits, [2, 8])
        self.assertEqual([r[3] for r in self.fake.requests], [502, 504, 200])
        for status in (502, 504):
            self.fake.requests.clear()
            self.fake.fail("PUT", "object", status, None, times=3)
            t = make(self.fake)
            with self.assertRaises(E) as cm:
                t.write("a.sge", b"zq7")
            self.assertEqual((str(cm.exception), cm.exception.retry), (E.UNAVAILABLE.format(status=status), True))
            self.assertEqual((len(self.fake.requests), t.waits), (3, [2, 8]))

    def test_a_refusal_isn_t_retried(self):
        for code, status in (("AccessDenied", 403), ("Zq7Weird", 400), ("Zq7Weird", 501)):   # (502: tried again, off-site 4)
            self.fake.requests.clear()
            self.fake.fail("PUT", "object", status, code)
            t = make(self.fake)
            with self.assertRaises(E):
                t.write("a.sge", b"zq7")
            self.assertEqual((len(self.fake.requests), t.waits), (1, []), code)

    def test_no_error_raised_inside_an_except_block(self):
        """In offsite_s3.py an except block only ever re-raises what it caught (a bare raise): a new exception raised
        there would carry the one being handled, and whatever it holds (an answer's line, say), in its __context__."""
        with open(os.path.join(ROOT, "server", "offsite_s3.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        found = [f"line {n.lineno}: {ast.unparse(n)}" for h in ast.walk(tree) if isinstance(h, ast.ExceptHandler)
                 for n in ast.walk(h) if isinstance(n, ast.Raise) and n.exc is not None]
        self.assertEqual(found, [])

    def test_a_connection_error_is_retried_and_said(self):
        t = make(self.fake)
        self.fake.stop()
        with self.assertRaises(E) as cm:
            t.write("a.sge", b"zq7")
        self.assertEqual(str(cm.exception), E.UNREACHABLE.format(why="it refused the connection"))
        self.assertEqual(t.waits, [2, 8])
        self.assertIsNone(cm.exception.__context__)


class Deadline(WithFake):
    """(off-site 4) Over https each small request has SMALL_DEADLINE in all (net.connection's deadline); a copy's bytes
    going or coming (a single PUT of a copy, a part, a download) have none, nor does anything over http."""
    lock = True

    def connections(self, endpoint):
        """net.connection recording (method of the request made on it, its deadline), and connecting to the fake over
        http whatever the scheme."""
        seen, real = [], net.connection

        def connect(permit, url, *a, deadline=None, **kw):
            conn = real(permit, url.replace("https://", "http://", 1), *a, **kw)
            put = conn.putrequest
            conn.putrequest = lambda method, line, **k: (seen.append((method, line.split("?")[1] if "?" in line else "",
                                                                      deadline)), put(method, line, **k))[1]
            return conn
        return seen, mock.patch.object(net, "connection", side_effect=connect)   # weakened: only its arguments; the deadline is net.py's, tested there

    def every_kind(self, t):
        big = fictional(300 << 10)
        small = fictional(1000)
        t.write("a.sge", b"zq7")                  # write
        t.read("a.sge")                           # read
        t.list()                                  # list
        t.lock_on()                               # lock_on
        t.delete("a.sge")                         # delete
        t.put(NAME, self.file(NAME, small), hashlib.sha256(small).hexdigest())   # a copy in one PUT
        t.get(NAME, os.path.join(self.dir, "got"))                                # a download
        os.remove(os.path.join(self.dir, NAME))
        with small_parts():
            t.put(NAME, self.file(NAME, big), hashlib.sha256(big).hexdigest())   # create, parts, complete
        self.fake.fail("PUT", "part", 403, "AccessDenied")
        os.remove(os.path.join(self.dir, NAME))
        with small_parts(), self.assertRaises(E):
            t.put(NAME, self.file(NAME, big), hashlib.sha256(big).hexdigest())   # create, a part refused, abort

    def test_small_https_requests_have_a_deadline(self):
        seen, patch = self.connections("https")
        t = make(self.fake, endpoint=f"https://{self.fake.host}")
        before = time.monotonic()
        with patch:
            self.every_kind(t)
        self.assertTrue(all(isinstance(d, float) and before + offsite_s3.SMALL_DEADLINE <= d
                            <= time.monotonic() + offsite_s3.SMALL_DEADLINE for _, _, d in seen if d is not None))
        with_one = {self.what(m, q) for m, q, d in seen if d is not None}
        without = [self.what(m, q) for m, q, d in seen if d is None]
        self.assertEqual(with_one, {"write", "read", "delete", "list", "lock", "create", "complete", "abort"})
        self.assertEqual(sorted(without), ["part"] * 6 + ["read", "write"], "every part, the copy's download and its one PUT")

    @staticmethod
    def what(method, query):
        names = {q.split("=")[0] for q in query.split("&") if q}
        if "partNumber" in names:
            return "part"
        if "uploadId" in names:
            return {"POST": "complete", "DELETE": "abort"}[method]
        if "uploads" in names:
            return "create"
        if "list-type" in names:
            return "list"
        if "object-lock" in names:
            return "lock"
        return {"PUT": "write", "GET": "read", "DELETE": "delete"}[method]

    def test_http_has_none(self):
        seen, patch = self.connections("http")
        with patch:
            self.every_kind(make(self.fake))
        self.assertGreater(len(seen), 10)
        self.assertEqual({d for _, _, d in seen}, {None})


class Gateway(WithFake):
    """Every request goes through net.py's gateway under the permit given: Outside connections' switches govern it,
    and each contact is recorded by its host alone."""

    def setting(self, key, value):
        def put(v):
            with contextlib.closing(dbm.connect()) as db:
                settings.put(db, key, v)
            settings.forget_saved()
        put(value)
        self.addCleanup(put, settings.SETTINGS[key].default)

    def test_off_under_outside_connections_refused_before_anything_is_sent(self):
        self.setting("outside.none", True)
        t = make(self.fake)
        for call in (lambda: t.write("a.sge", b"zq7"), t.list, lambda: t.read("a.sge"), lambda: t.delete("a.sge")):
            with self.assertRaisesRegex(net.Refused, "No outside connections at all"):
                call()
        self.assertEqual((self.fake.requests, t.contacts, t.waits), ([], [], []))

    def test_off_site_backups_switched_off_refused_before_anything_is_sent(self):   # (Task 4: the kind's own switch)
        self.setting("outside.offsite", False)
        t = make(self.fake)
        for call in (lambda: t.write("a.sge", b"zq7"), t.list, lambda: t.read("a.sge"), lambda: t.delete("a.sge")):
            with self.assertRaisesRegex(net.Refused, "^Sanguity won't contact 127.0.0.1:[0-9]+: Off-site backups is off "
                                                     "under Outside connections.$"):
                call()
        self.assertEqual((self.fake.requests, t.contacts, t.waits), ([], [], []))

    def test_the_contact_is_recorded_with_its_host_only(self):
        t = make(self.fake)
        t.write("a.sge", b"zq7")
        t.list()
        t.read("a.sge")
        self.assertEqual(t.contacts, [(self.fake.host, PURPOSE)])
        other = make(self.fake)
        other.list()
        self.assertEqual(other.contacts, [(self.fake.host, PURPOSE)], "once per permit")

    def test_a_host_the_permit_doesn_t_allow(self):
        t = make(self.fake, hosts={"s3.example.test"})
        with self.assertRaisesRegex(net.Refused, "isn't one of the hosts allowed for off-site backups"):
            t.write("a.sge", b"zq7")
        self.assertEqual(self.fake.requests, [])



SMALL_PARTS = dict(PART=64 << 10, SINGLE_MOST=128 << 10)   # 16 MB parts are too slow for a unit test
NAME = "sanguity-backup-20261211-030000.tar.gz.sge"


@contextlib.contextmanager
def small_parts(**more):
    with contextlib.ExitStack() as stack:
        for k, v in {**SMALL_PARTS, **more}.items():
            stack.enter_context(mock.patch.object(offsite_s3, k, v))   # weakened: 16 MB parts are too slow for a unit test; the logic is the same
        yield


class Multipart(WithFake):
    """A copy larger than SINGLE_MOST goes in parts of PART: each part's own SHA-256 signed and its Content-MD5 sent,
    the whole file's hash checked before Complete; any failure after the upload began aborts it."""

    def big(self, n=300 << 10):
        data = fictional(n)
        return data, self.file(NAME, data), hashlib.sha256(data).hexdigest()

    def test_a_large_copy_goes_in_parts_each_signed(self):
        data, path, sha = self.big()
        seen = []
        with small_parts():
            make(self.fake).put(NAME, path, sha, progress=lambda d, n: seen.append((d, n)))
        self.assertEqual([r[4] for r in self.fake.requests], ["create"] + ["part"] * 5 + ["complete"])
        self.assertEqual([r[2]["partNumber"] for r in self.fake.seen("PUT", "part")], ["1", "2", "3", "4", "5"])
        self.assertEqual({r[3] for r in self.fake.requests}, {200})   # each part's sha256 and Content-MD5 checked there
        self.assertEqual(self.stored("sanguity/" + NAME), data)
        self.assertEqual(self.fake.uploads, {})
        self.assertEqual(seen[-1], (len(data), len(data)))
        self.assertEqual([d for d, _ in seen], sorted(d for d, _ in seen))

    def test_a_failed_part_aborts_the_upload(self):
        data, path, sha = self.big()
        self.fake.fail("PUT", "part", 403, "AccessDenied")
        with small_parts(), self.assertRaises(E) as cm:
            make(self.fake).put(NAME, path, sha)
        self.assertEqual(str(cm.exception), E.ACCESS_DENIED)
        self.assertEqual([r[4] for r in self.fake.requests], ["create", "part", "abort"])
        self.assertEqual((self.fake.uploads, self.fake.keys()), ({}, []))

    def test_a_complete_that_answers_200_with_an_error_aborts(self):
        data, path, sha = self.big()
        self.fake.complete_error = "InternalError"
        t = make(self.fake)
        with small_parts(), self.assertRaises(E) as cm:
            t.put(NAME, path, sha)
        self.assertEqual(str(cm.exception), E.UNAVAILABLE.format(status=500))
        self.assertEqual([r[4] for r in self.fake.requests], ["create"] + ["part"] * 5 + ["complete"] * 3 + ["abort"])
        self.assertEqual(t.waits, [2, 8], "tried again, as an InternalError is")
        self.assertEqual((self.fake.uploads, self.fake.keys()), ({}, []))

    def test_too_many_parts_refused_before_anything_is_sent(self):
        data, path, sha = self.big()
        with small_parts(MOST_PARTS=4), self.assertRaises(E) as cm:   # weakened: 10,000 parts are too slow for a unit test
            make(self.fake).put(NAME, path, sha)
        self.assertEqual(str(cm.exception), E.TOO_BIG)
        self.assertEqual(self.fake.requests, [])

    def test_a_file_changed_while_sent_isn_t_kept(self):
        data, path, sha = self.big()

        def change(fake, bucket, key, query):
            if query.get("partNumber") == "2":
                with open(path, "r+b") as f:
                    f.seek(250 << 10)
                    f.write(bytes([data[250 << 10] ^ 1]))
        self.fake.on_put = change
        with small_parts(), self.assertRaises(E) as cm:
            make(self.fake).put(NAME, path, sha)
        self.assertEqual(str(cm.exception), E.CHANGED)
        self.assertEqual([r[4] for r in self.fake.requests], ["create"] + ["part"] * 5 + ["abort"])
        self.assertEqual((self.fake.uploads, self.fake.keys()), ({}, []))

    def test_a_single_copy_changed_while_sent_isn_t_kept(self):
        data, path, sha = self.big(100 << 10)
        with open(path, "r+b") as f:   # changed after it was sealed
            f.write(b"\x00")
        with small_parts(), self.assertRaises(E) as cm:
            make(self.fake).put(NAME, path, sha)
        self.assertEqual(str(cm.exception), E.CHANGED)
        self.assertEqual(self.fake.requests, [])
        real = offsite_s3._File.pieces

        def changing(body):   # changed between the hashing and the sending: its last piece never leaves
            with open(body.path, "r+b") as f:
                f.write(b"\x01")
            yield from real(body)
        with open(path, "wb") as f:
            f.write(data)
        with small_parts(), mock.patch.object(offsite_s3._File, "pieces", changing), self.assertRaises(E) as cm:   # weakened: a change made at the one moment between the hash and the send
            make(self.fake).put(NAME, path, sha)
        self.assertEqual(str(cm.exception), E.CHANGED)
        self.assertEqual(self.fake.keys(), [])

    def test_stopping_aborts(self):
        data, path, sha = self.big()
        stop = [False]
        self.fake.on_put = lambda fake, bucket, key, query: stop.__setitem__(0, True)
        with small_parts(), self.assertRaises(E) as cm:
            make(self.fake, stop=lambda: stop[0]).put(NAME, path, sha)
        self.assertEqual(str(cm.exception), E.STOPPED)
        self.assertEqual([r[4] for r in self.fake.requests], ["create", "part", "abort"])
        self.assertEqual((self.fake.uploads, self.fake.keys()), ({}, []))

    def test_an_upload_id_or_etag_that_isn_t_one(self):
        data, path, sha = self.big()
        real = self.fake._send

        def odd(h, status, body=b"", headers=()):
            headers = [(k, 'x"\x7f' if k == "ETag" else v) for k, v in headers]
            real(h, status, body, headers)
        self.fake._send = odd
        with small_parts(), self.assertRaises(E) as cm:
            make(self.fake).put(NAME, path, sha)
        self.assertEqual(str(cm.exception), E.NOT_S3)
        self.assertEqual(self.fake.requests[-1][4], "abort")
        self.assertEqual(self.fake.uploads, {})


class Lock(WithFake):
    """Object lock: a copy sent with COMPLIANCE mode and its until date, in one PUT or on its CreateMultipartUpload;
    whether the bucket has lock on."""
    lock = True

    def test_a_locked_copy_carries_its_lock_and_md5(self):
        until = 1799550000   # 2027-01-10T03:00:00Z
        small = fictional(1000)
        make(self.fake).put(NAME, self.file(NAME, small), hashlib.sha256(small).hexdigest(), lock_until=until)
        o = self.fake.objects[fakes3.BUCKET]["sanguity/" + NAME]
        self.assertEqual((o["data"], o["lock_until"], o["mode"]), (small, until, "COMPLIANCE"))
        large = fictional(300 << 10, b"zq7 large")
        os.remove(os.path.join(self.dir, NAME))
        with small_parts():
            make(self.fake).put(NAME, self.file(NAME, large), hashlib.sha256(large).hexdigest(), lock_until=until + 1)
        o = self.fake.objects[fakes3.BUCKET]["sanguity/" + NAME]
        self.assertEqual((o["data"], o["lock_until"], o["mode"]), (large, until + 1, "COMPLIANCE"))
        self.assertEqual(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(until)), "2027-01-10T03:00:00Z")
        with self.assertRaises(E) as cm:   # locked: the storage refuses to delete it
            make(self.fake).delete(NAME)
        self.assertEqual(str(cm.exception), E.NO_DELETE)

    def test_lock_on_detected(self):
        self.assertIs(make(self.fake).lock_on(), True)
        self.fake.lock = False
        self.assertIs(make(self.fake).lock_on(), False)
        self.fake.fail("GET", "lock", 403, "AccessDenied")
        with self.assertRaises(E) as cm:
            make(self.fake).lock_on()
        self.assertEqual(str(cm.exception), E.ACCESS_DENIED)

    def test_a_lock_on_a_bucket_without_one_is_refused_there(self):
        self.fake.lock = False
        with self.assertRaises(E):
            make(self.fake).write("a.sge", b"zq7", lock_until=1799550000)
        self.assertEqual(self.fake.keys(), [])


class Speed(WithFake):
    """The upload speed limit: a token bucket in the sending loop, timed with an injected clock."""

    def clocked(self, **kw):
        now, waits = [time.time()], []

        def sleep(s):
            waits.append(s)
            now[0] += s
        return make(self.fake, clock=lambda: now[0], sleep=sleep, **kw), waits

    def test_the_limit_with_a_fake_clock(self):
        data = fictional(1 << 20)
        t, waits = self.clocked(limit_kbps=100)
        t.put(NAME, self.file(NAME, data), hashlib.sha256(data).hexdigest())
        self.assertEqual(self.stored("sanguity/" + NAME), data)
        self.assertTrue(9.0 <= sum(waits) <= 10.5, sum(waits))
        self.assertLessEqual(max(waits), 1.0)

    def test_no_limit_never_sleeps(self):
        data = fictional(1 << 20)
        t, waits = self.clocked()
        t.put(NAME, self.file(NAME, data), hashlib.sha256(data).hexdigest())
        self.assertEqual(waits, [])

    def test_the_bucket(self):
        now, waits = [0.0], []
        limit = offsite_s3.Limit(1000, lambda: now[0], lambda s: (waits.append(s), now.__setitem__(0, now[0] + s)))
        limit.take(65536)   # the bucket holds at least one piece
        self.assertEqual(waits, [])
        limit.take(1500)
        self.assertAlmostEqual(sum(waits), 1.5)
        self.assertEqual(max(waits), 1.0)
        offsite_s3.Limit(0, lambda: 0, lambda s: self.fail("no limit, no sleep")).take(1 << 30)


class Test(WithFake):
    """Test connection: write, list, read back, delete and the lock, each said in words; the first that fails ends it."""

    def test_every_step_passes(self):
        steps = make(self.fake).test()
        self.assertEqual([s["step"] for s in steps], ["write", "list", "read", "delete", "lock"])
        self.assertTrue(all(s["ok"] for s in steps), steps)
        name = re.fullmatch(r"Wrote a test file, (sanguity-test-[0-9a-f]{16}\.txt)\.", steps[0]["said"]).group(1)
        self.assertEqual([s["said"] for s in steps[1:]],
                         ["Listed the folder, and the test file is there.", "Read the test file back, unchanged.",
                          "Deleted the test file.", "Object lock isn't on for this bucket. Copies aren't locked."])
        self.assertEqual(self.fake.keys(), [])
        self.assertIn(("PUT", f"/my-sanguity/sanguity/{name}"), [r[:2] for r in self.fake.requests])
        self.fake.lock = True
        self.assertEqual(make(self.fake).test(lock_days=30)[-1],
                         {"step": "lock", "ok": True, "said": "Object lock is on for this bucket, so copies can be locked."})

    def test_storage_deletes_leaves_the_file(self):
        steps = make(self.fake).test(deletes="storage")
        self.assertTrue(all(s["ok"] for s in steps), steps)
        self.assertEqual(steps[3]["said"], "Left the test file for your storage's own rule to delete, as “My storage "
                                           "does” asks.")
        (key,) = self.fake.keys()
        self.assertRegex(key, r"^sanguity/sanguity-test-[0-9a-f]{16}\.txt$")
        self.assertEqual(self.stored(key), b"Sanguity's connection test. Safe to delete.\n")
        self.assertEqual(self.fake.seen("DELETE"), [])

    def test_a_lock_asked_for_without_lock_on(self):
        steps = make(self.fake).test(lock_days=30)
        self.assertEqual(steps[-1], {"step": "lock", "ok": False,
                                     "said": "Object lock isn't on for this bucket, so copies can't be locked. Turn it on "
                                             "when making a bucket, or set the lock to 0 days."})

    def test_a_storage_that_won_t_say_about_object_lock(self):
        """(#156, off-site 8) R2 has no such request, and a key given only what copies need may not ask: with no lock
        asked for the test still passes, saying it couldn't tell. With one asked for it fails: copies couldn't be locked."""
        for status, code in ((501, "NotImplemented"), (403, "AccessDenied"), (400, "InvalidRequest"), (405, "MethodNotAllowed"),
                             (404, "NotFound")):
            with self.subTest(status=status):
                self.fake.fail("GET", "lock", status, code)
                self.assertEqual(make(self.fake).test()[-1], {"step": "lock", "ok": True, "said": offsite_s3.LOCK_UNKNOWN})
                self.fake.fail("GET", "lock", status, code)
                self.assertEqual(make(self.fake).test(lock_days=30)[-1],
                                 {"step": "lock", "ok": False, "said": offsite_s3.LOCK_UNKNOWN_ASKED})
        self.assertEqual(offsite_s3.LOCK_UNKNOWN,
                         "Couldn't tell whether this bucket has object lock: the storage doesn't say, or the key isn't allowed "
                         "to ask. Sanguity won't lock copies there.")
        self.assertEqual(offsite_s3.LOCK_UNKNOWN_ASKED,
                         "Couldn't tell whether this bucket has object lock, so copies can't be locked. Set the lock to 0 days, "
                         "or let the key read the bucket's object lock.")

    def test_a_storage_that_answers_the_lock_question_with_something_else(self):
        """One that ignores ?object-lock and lists the bucket hasn't said there's no lock."""
        query = {"list-type": "2", "prefix": "sanguity/"}
        self.fake._on_lock = lambda h, method, bucket, key, _query, body: self.fake._on_list(h, method, bucket, key, query, body)
        self.assertIsNone(make(self.fake).lock_on())
        self.assertEqual(make(self.fake).test()[-1], {"step": "lock", "ok": True, "said": offsite_s3.LOCK_UNKNOWN})
        self.assertEqual(make(self.fake).test(lock_days=30)[-1]["said"], offsite_s3.LOCK_UNKNOWN_ASKED)

    def test_a_lock_question_that_only_failed_is_never_a_pass(self):
        """A bucket that may well have a lock: one question that failed (not answering, asked to slow down, another
        refusal's own reason, an answer from something before the storage) still fails the test, in its own words."""
        self.fake.lock = True
        for status, code, times, said in ((503, None, 3, E.UNAVAILABLE.format(status=503)), (503, "SlowDown", 3, E.SLOW_DOWN),
                                          (500, "InternalError", 3, E.UNAVAILABLE.format(status=500)),
                                          (520, None, 1, E.UNAVAILABLE.format(status=520)),
                                          (429, "TooManyRequests", 1, E.OTHER.format(status=429)),
                                          (403, "SignatureDoesNotMatch", 1, E.WRONG_SECRET),
                                          (403, "RequestTimeTooSkewed", 1, E.SKEWED), (404, "NoSuchBucket", 1, E.NO_BUCKET)):
            with self.subTest(status=status, code=code):
                self.fake.fail("GET", "lock", status, code, times=times)
                self.assertEqual(make(self.fake).test()[-1], {"step": "lock", "ok": False, "said": said})
        for status in (200, 403):   # (a page of a proxy's, not the storage's)
            with self.subTest(html=status):
                self.fake._on_lock = lambda h, *_a, status=status: self.fake._send(h, status, b"<html><p>zq7 not closed</html>")
                self.assertEqual(make(self.fake).test()[-1], {"step": "lock", "ok": False, "said": E.NOT_S3})

    def test_the_first_failing_step_ends_it(self):
        self.fake.fail("PUT", "object", 403, "AccessDenied")
        self.assertEqual(make(self.fake).test(), [{"step": "write", "ok": False, "said": E.ACCESS_DENIED}])
        self.fake.requests.clear()
        self.fake.fail("GET", "object", 403, "AccessDenied")
        steps = make(self.fake).test()
        self.assertEqual([(s["step"], s["ok"]) for s in steps], [("write", True), ("list", True), ("read", False)])
        self.assertEqual(steps[-1]["said"], E.ACCESS_DENIED)
        self.assertEqual(self.fake.keys(), [], "the test file still deleted, quietly")
        self.fake.message = "zq7-provider-text"
        self.fake.fail("GET", "list", 403, "AccessDenied")
        self.assertNotIn("zq7-provider-text", repr(make(self.fake).test()))

    def test_a_changed_read_is_said(self):
        self.fake.on_put = lambda fake, bucket, key, query: fake.objects[bucket][key].update(data=b"zq7 changed")
        steps = make(self.fake).test()
        self.assertEqual(steps[-1], {"step": "read", "ok": False, "said": "Read the test file back, but it had changed."})

    def test_off_under_outside_connections_said(self):
        with contextlib.closing(dbm.connect()) as db:
            settings.put(db, "outside.none", True)
        settings.forget_saved()
        try:
            steps = make(self.fake).test()
        finally:
            with contextlib.closing(dbm.connect()) as db:
                settings.put(db, "outside.none", False)
            settings.forget_saved()
        self.assertEqual(len(steps), 1)
        self.assertFalse(steps[0]["ok"])
        self.assertIn("No outside connections at all", steps[0]["said"])
        self.assertEqual(self.fake.requests, [])


class Stale(WithFake):
    """Uploads begun and never finished (a stop in the middle) are aborted once they're a week old: only the folder's
    own, and only for a copy's name."""

    def test_unfinished_uploads_older_than_7_days_are_aborted(self):
        now = self.fake.clock()
        for uid, key, age in (("old", "sanguity/" + NAME, 8 * 86400), ("new", "sanguity/" + NAME, 3600),
                              ("other", "elsewhere/" + NAME, 8 * 86400), ("odd", "sanguity/not-a-copy.bin", 8 * 86400),
                              ("deep", "sanguity/sub/" + NAME, 8 * 86400)):
            self.fake.uploads[uid] = {"bucket": fakes3.BUCKET, "key": key, "parts": {}, "initiated": now - age,
                                      "lock_until": None, "mode": None}
        self.assertEqual(make(self.fake).abort_stale(), 1)
        self.assertEqual(sorted(self.fake.uploads), ["deep", "new", "odd", "other"])
        self.assertEqual([r[2]["uploadId"] for r in self.fake.seen("DELETE", "abort")], ["old"])


class Guides(unittest.TestCase):
    """docs/off-site-storage.md (off-site 8): each provider's settings, checked against its own pages and dated; the
    Amazon policy is what the requests above need; no prices, and nobody recommended."""
    PROVIDERS = {"Amazon S3": "docs.aws.amazon.com", "Backblaze B2": "www.backblaze.com", "Cloudflare R2": "developers.cloudflare.com",
                 "Hetzner Storage Box": "docs.hetzner.com", "Nextcloud": "docs.nextcloud.com", "Wasabi": "docs.wasabi.com"}

    def setUp(self):
        with open(os.path.join(ROOT, "docs", "off-site-storage.md"), encoding="utf-8") as f:
            self.doc = f.read()

    def test_each_provider_in_order_checked_and_linked(self):
        parts = re.split(r"^## (.+)$", self.doc, flags=re.M)
        self.assertEqual(parts[1::2], ["What every storage needs", *self.PROVIDERS, "Other storage"])
        self.assertEqual(list(self.PROVIDERS), sorted(self.PROVIDERS))
        for name, text in zip(parts[1::2], parts[2::2]):
            if name in self.PROVIDERS:
                with self.subTest(provider=name):
                    self.assertRegex(text, r"Checked against [^\n]+ on \d{4}-\d{2}-\d{2}: \[")
                    self.assertIn(f"](https://{self.PROVIDERS[name]}/", text)

    def test_the_amazon_policy_is_what_the_requests_need(self):
        block, = re.findall(r"^  ```json\n(.+?)^  ```$", self.doc, flags=re.M | re.S)
        policy = json.loads(block)
        actions = [a for s in policy["Statement"] for a in ([s["Action"]] if isinstance(s["Action"], str) else s["Action"])]
        self.assertEqual(sorted(actions), sorted([
            "s3:ListBucket", "s3:ListBucketMultipartUploads", "s3:GetBucketObjectLockConfiguration", "s3:GetObject",
            "s3:PutObject", "s3:DeleteObject", "s3:AbortMultipartUpload"]))
        self.assertEqual({s["Effect"] for s in policy["Statement"]}, {"Allow"})

    def test_no_prices_and_nobody_recommended(self):
        for word in ("$", "€", "cheap", "recommend"):
            self.assertNotIn(word, self.doc.lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
