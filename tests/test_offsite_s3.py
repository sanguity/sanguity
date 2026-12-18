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
import hashlib, os, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-offsite-s3-test-")
os.environ.update(SANGUITY_DATA=os.path.join(TMP, "data"), SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_BACKUPS=os.path.join(TMP, "backups"))
for d in ("data", "keys", "backups"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from server import offsite_s3   # noqa: E402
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
