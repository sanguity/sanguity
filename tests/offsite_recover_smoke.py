#!/usr/bin/env python3
"""CI smoke helper for off-site disaster recovery (#156, slice 5) against a MinIO container.

Subcommands:
  bucket --endpoint URL --bucket NAME --access-key ID --secret SECRET [--region REGION]
         Runs inside the app image: makes the bucket with one signed PUT using server.offsite_s3.sign.
  send --base URL --endpoint URL --bucket NAME --access-key ID --secret SECRET --phrase-file PATH --state-file PATH
         Runs on the CI runner (stdlib only): signs in as smoke, configures off-site copies over the API, waits for an
         upload and a passing check, writes the phrase words (mode 600), and saves manage list + events count.
  compare --base URL --bucket NAME --state-file PATH
         Runs on the CI runner (stdlib only): verifies the restored install's manage list and events count match the
         saved ones, and GET /api/offsite has the same bucket with has_phrase False.
"""
import argparse, hashlib, http.client, http.cookiejar, json, os, subprocess, sys, time, urllib.error, urllib.parse, urllib.request

USER, PW = "smoke", "a long smoke test passphrase"


def _bucket(args):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from server import offsite_s3
    u = urllib.parse.urlsplit(args.endpoint.rstrip("/"))
    port = u.port or (443 if u.scheme == "https" else 80)
    host = u.netloc
    path = f"/{args.bucket}"
    empty_sha = hashlib.sha256(b"").hexdigest()
    headers = offsite_s3.sign(
        "PUT", host, path, {}, {}, empty_sha,
        args.access_key, args.secret, args.region, int(time.time()),
    )
    conn_cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(u.hostname, port, timeout=30)
    try:
        conn.request("PUT", path, body=b"", headers=headers)
        resp = conn.getresponse()
        body = resp.read()
        if resp.status not in (200, 409):
            raise SystemExit(f"bucket PUT failed: HTTP {resp.status} {body[:200]!r}")
        print(f"Bucket {args.bucket} ready (HTTP {resp.status}).")
    finally:
        conn.close()


def _client(base):
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def req(path, body=None, method=None):
        h = {}
        if body is not None or method not in (None, "GET"):
            h = {"X-Sanguity": "1", "Origin": base, "Content-Type": "application/json"}
        r = urllib.request.Request(
            base + path,
            data=None if body is None else json.dumps(body).encode(),
            headers=h,
            method=method,
        )
        try:
            with opener.open(r, timeout=60) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", errors="replace")
            raise SystemExit(f"{method or 'GET'} {path} -> HTTP {e.code}: {raw[:300]}")

    return req


def _wait_backup(req, rid, timeout=180):
    end = time.time() + timeout
    while time.time() < end:
        _, view = req("/api/backups")
        for r in view.get("runs", []):
            if r["id"] == rid and r["state"] in ("done", "failed"):
                if r["state"] != "done":
                    raise SystemExit(f"fresh backup failed: {r}")
                return r["file"]
        time.sleep(2)
    raise SystemExit(f"backup run {rid} timed out")


def _wait_run(req, rid, timeout=180):
    end = time.time() + timeout
    while time.time() < end:
        _, view = req("/api/offsite")
        for r in view.get("runs", []):
            if r["id"] == rid and r["state"] in ("done", "failed"):
                return r, view
        time.sleep(2)
    raise SystemExit(f"off-site run {rid} timed out")


def _manage_list_and_events():
    out = subprocess.check_output(
        ["docker", "compose", "exec", "-T", "app", "python", "-m", "server.manage", "list"],
        text=True,
    )
    events = int(subprocess.check_output(
        ["docker", "compose", "exec", "-T", "app", "python", "-c",
         "from server import db; c=db.connect(); print(c.execute('SELECT COUNT(*) FROM events').fetchone()[0]); c.close()"],
        text=True,
    ).strip())
    return out.strip(), events


def _send(args):
    base = args.base.rstrip("/")
    req = _client(base)
    req("/api/login", {"username": USER, "password": PW}, "POST")
    # Fresh check password confirmation isn't required if just signed in (session is fresh).
    test_body = {
        "kind": "s3", "endpoint": args.endpoint, "region": args.region,
        "bucket": args.bucket, "prefix": args.prefix, "addressing": "path",
        "access_key_id": args.access_key, "secret": args.secret,
        "deletes": "sanguity", "lock_days": 0,
    }
    st, tres = req("/api/offsite/test", test_body, "POST")
    if st != 200 or not tres.get("ok"):
        raise SystemExit(f"off-site test failed: {tres}")
    _, phrase = req("/api/offsite/phrase", {}, "POST")
    words = phrase["words"]
    pos = phrase["positions"]
    req("/api/offsite/phrase/confirm", {
        "w1": words[pos[0] - 1], "w2": words[pos[1] - 1], "saved": True,
    }, "POST")
    cfg_body = {
        "kind": "s3", "endpoint": args.endpoint, "region": args.region,
        "bucket": args.bucket, "prefix": args.prefix, "addressing": "path",
        "access_key_id": args.access_key, "secret": args.secret,
        "escrow": True, "deletes": "sanguity", "lock_days": 0,
    }
    _, cfg = req("/api/offsite", cfg_body, "PUT")
    # PUT /api/offsite auto-queues uploading any earlier backup (which predates off-site settings).
    if cfg.get("id") is not None:
        first_run, _ = _wait_run(req, cfg["id"])
        if first_run["state"] != "done":
            raise SystemExit(f"initial off-site upload failed: {first_run}")
    # Take a fresh backup so the recovered copy includes the configured off-site bucket.
    _, bk = req("/api/backups", {}, "POST")
    fresh_name = _wait_backup(req, bk["id"])
    _, sent = req("/api/offsite/send", {}, "POST")
    run, view = _wait_run(req, sent["id"])
    if run["state"] != "done":
        raise SystemExit(f"off-site upload failed: {run}")
    copies = view.get("copies") or []
    if not copies:
        raise SystemExit("no off-site copy listed after upload")
    name = max(c["name"] for c in copies)
    if fresh_name and name != fresh_name:
        raise SystemExit(f"newest off-site copy {name} != fresh backup {fresh_name}")
    _, chk = req("/api/offsite/check", {"name": name}, "POST")
    crun, _ = _wait_run(req, chk["id"])
    if crun["state"] != "done" or not crun.get("ok"):
        raise SystemExit(f"off-site check failed: {crun}")
    fd = os.open(args.phrase_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write(" ".join(words) + "\n")
    listed, events = _manage_list_and_events()
    with open(args.state_file, "w", encoding="utf-8") as f:
        json.dump({"list": listed, "events": events, "copy": name}, f)
    print(f"Sent and checked {name} ({events} events).")


def _compare(args):
    base = args.base.rstrip("/")
    req = _client(base)
    req("/api/login", {"username": USER, "password": PW}, "POST")
    with open(args.state_file, encoding="utf-8") as f:
        want = json.load(f)
    listed, events = _manage_list_and_events()
    if listed != want["list"]:
        raise SystemExit(f"manage list mismatch:\n  before: {want['list']}\n  after:  {listed}")
    if events != want["events"]:
        raise SystemExit(f"events count mismatch: before={want['events']} after={events}")
    _, view = req("/api/offsite")
    if view["settings"]["bucket"] != args.bucket:
        raise SystemExit(f"bucket mismatch: {view['settings']['bucket']} != {args.bucket}")
    if view.get("has_phrase") is not False:
        raise SystemExit("expected has_phrase to be False after disaster recovery")
    print(f"Recovered install matches original ({events} events, bucket {args.bucket}, has_phrase False).")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bucket")
    b.add_argument("--endpoint", required=True)
    b.add_argument("--bucket", required=True)
    b.add_argument("--access-key", required=True)
    b.add_argument("--secret", required=True)
    b.add_argument("--region", default="us-east-1")
    s = sub.add_parser("send")
    s.add_argument("--base", default="http://127.0.0.1:8730")
    s.add_argument("--endpoint", required=True)
    s.add_argument("--bucket", required=True)
    s.add_argument("--prefix", default="sanguity")
    s.add_argument("--access-key", required=True)
    s.add_argument("--secret", required=True)
    s.add_argument("--region", default="us-east-1")
    s.add_argument("--phrase-file", required=True)
    s.add_argument("--state-file", required=True)
    c = sub.add_parser("compare")
    c.add_argument("--base", default="http://127.0.0.1:8730")
    c.add_argument("--bucket", required=True)
    c.add_argument("--state-file", required=True)
    args = ap.parse_args()
    {"bucket": _bucket, "send": _send, "compare": _compare}[args.cmd](args)


if __name__ == "__main__":
    main()
