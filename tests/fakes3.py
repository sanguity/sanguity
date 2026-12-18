"""A fake S3-compatible storage for the off-site tests (#156, tests/test_offsite_s3.py and tests/test_offsite_jobs.py).

Standard library only, and nothing from server/: its signature check is written apart, from AWS's description of
SigV4 (tests/test_offsite_s3.py pins it to AWS's own examples), so the server's signing is checked against something
that isn't itself.
"""
import hashlib, hmac

ACCESS_KEY_ID = "ZQ7FICTIONALKEYID000"
SECRET = "zq7FictionalSecretKey/ForTestsOnly000000"   # fictional, 40 characters
REGION, BUCKET = "us-west-004", "my-sanguity"


def _encode(text):
    """URI-encode as AWS describes it: unreserved characters (A-Z, a-z, 0-9, '-', '.', '_', '~') kept, every other
    byte of the UTF-8 as %XY with upper-case hex."""
    out = []
    for b in text.encode("utf-8"):
        c = chr(b)
        out.append(c if c.isascii() and (c.isalnum() or c in "-._~") else "%%%02X" % b)
    return "".join(out)


def signature(secret, region, method, path, query, headers, payload_sha256, amzdate):
    """The SigV4 signature (hex) of a request to S3: path as sent before encoding, query {name: value}, headers {name:
    value} of every header signed, amzdate as x-amz-date has it (YYYYMMDDTHHMMSSZ)."""
    uri = "/".join(_encode(part) for part in path.split("/"))
    pairs = sorted((_encode(k), _encode(v)) for k, v in query.items())
    query_string = "&".join(k + "=" + v for k, v in pairs)
    names = sorted(h.lower() for h in headers)
    values = {h.lower(): " ".join(str(v).strip().split(" ")) for h, v in headers.items()}
    values = {h: " ".join(w for w in v.split(" ") if w) for h, v in values.items()}
    canonical_headers = "".join(n + ":" + values[n] + "\n" for n in names)
    request = method + "\n" + uri + "\n" + query_string + "\n" + canonical_headers + "\n" + ";".join(names) + "\n" + payload_sha256
    day = amzdate[:8]
    scope = day + "/" + region + "/s3/aws4_request"
    string_to_sign = "AWS4-HMAC-SHA256\n" + amzdate + "\n" + scope + "\n" + hashlib.sha256(request.encode("utf-8")).hexdigest()
    key = ("AWS4" + secret).encode("utf-8")
    for part in (day, region, "s3", "aws4_request"):
        key = hmac.new(key, part.encode("utf-8"), hashlib.sha256).digest()
    return hmac.new(key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

