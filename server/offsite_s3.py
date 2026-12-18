"""Off-site backups (#156), slice 3: an S3-compatible storage as an off-site target (AWS S3, Backblaze B2, Cloudflare
R2, Wasabi, MinIO...). The only code that talks S3.

It imports no network module: every request gets a new connection from net.connection (the one way out, server/net.py)
under the permit it is given (offsite_jobs.permit: the storage's host alone, read again before each request), and
http.client's connection methods are called on that object. http:// is taken only when every address the host has is
on the local network (net.local_address), and the request is then connected to the address checked, never looked up
again (as notify._local_only does).

Signing is SigV4 (AWS4-HMAC-SHA256), with the standard library's hashlib and hmac: the secret key never leaves this
server, only the access key id and a signature derived from the secret, the day, the region and the request. The body's
own SHA-256 is always signed (x-amz-content-sha256, never UNSIGNED-PAYLOAD), and Content-MD5 goes on every PUT and
every part, so the storage refuses bytes changed on the way.

  sign(method, host, path, query, headers, payload_sha256, access_key_id, secret, region, when) -> the headers to send
"""
import hashlib, hmac, re, time, urllib.parse

ALGORITHM, SERVICE, REGION_DEFAULT = "AWS4-HMAC-SHA256", "s3", "us-east-1"
_HEX64 = re.compile(r"[0-9a-f]{64}")
_BREAKS = re.compile(r"[\r\n]")


# ---------------------------------------------------------------- SigV4

def _quote(text):
    """RFC 3986 percent-encoding as SigV4 has it: every byte but A-Z a-z 0-9 - _ . ~, in UTF-8."""
    return urllib.parse.quote(text, safe="-_.~")


def canonical_path(path):
    """The request's path, each segment encoded once (S3 is never encoded twice), its slashes kept."""
    return "/".join(_quote(seg) for seg in path.split("/"))


def canonical_query(query):
    """The query, each name and value encoded, sorted by encoded name then value; an empty value is "name="."""
    return "&".join(f"{k}={v}" for k, v in sorted((_quote(str(k)), _quote(str(v))) for k, v in (query or {}).items()))


def _headers(headers):
    """{lower-case name: value with its ends stripped and inner runs of spaces made one}, sorted by name."""
    return dict(sorted((str(k).lower().strip(), re.sub(" +", " ", str(v).strip())) for k, v in headers.items()))


def canonical_request(method, path, query, headers, payload_sha256):
    """SigV4's canonical request: the method, path, query, each header as "name:value\\n", the signed names, the
    payload's hash. headers: every header signed, host, x-amz-date and x-amz-content-sha256 among them."""
    h = _headers(headers)
    return "\n".join([method, canonical_path(path), canonical_query(query), "".join(f"{k}:{v}\n" for k, v in h.items()),
                      ";".join(h), payload_sha256])


def _hmac(key, text):
    return hmac.new(key, text.encode("utf-8"), hashlib.sha256).digest()


def signing_key(secret, day, region):
    """The day's key for this region and S3: an HMAC-SHA256 chain from "AWS4" + secret. Never sent."""
    k = _hmac(("AWS4" + secret).encode("utf-8"), day)
    k = _hmac(k, region)
    k = _hmac(k, SERVICE)
    return _hmac(k, "aws4_request")


def sign(method, host, path, query, headers, payload_sha256, access_key_id, secret, region, when):
    """The headers to send: headers, plus host, x-amz-date, x-amz-content-sha256 and authorization, all of them signed.
    when: epoch seconds (UTC). ValueError for an unsigned payload (the body's own SHA-256, 64 lower-case hex, is always
    signed) or a value that would break a header's line; the message never holds a value."""
    if not isinstance(payload_sha256, str) or not _HEX64.fullmatch(payload_sha256):
        raise ValueError("The payload's SHA-256 is always signed: 64 lower-case hex digits.")
    amzdate = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(when))
    day = amzdate[:8]
    every = {**{str(k).lower(): v for k, v in headers.items()}, "host": host, "x-amz-date": amzdate,
             "x-amz-content-sha256": payload_sha256}
    canonical = canonical_request(method, path, query, every, payload_sha256)
    scope = f"{day}/{region}/{SERVICE}/aws4_request"
    to_sign = "\n".join([ALGORITHM, amzdate, scope, hashlib.sha256(canonical.encode("utf-8")).hexdigest()])
    signature = hmac.new(signing_key(secret, day, region), to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    out = {**_headers(every), "authorization": f"{ALGORITHM} Credential={access_key_id}/{scope}, "
                                               f"SignedHeaders={';'.join(_headers(every))}, Signature={signature}"}
    if any(_BREAKS.search(str(k)) or _BREAKS.search(str(v)) for k, v in out.items()):
        raise ValueError("A header to send would break its line.")
    return out
