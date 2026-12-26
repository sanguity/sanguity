#!/usr/bin/env python3
"""Smoke test of a running install, the way a new user meets it: through nginx, from first-run setup to a document.

  docker compose up -d --build
  python3 tests/docker_smoke.py --code "$(docker compose logs app | grep -o 'Setup code: [A-Z0-9-]*' | tail -1 | cut -d' ' -f3)"

Options: --base URL (default http://127.0.0.1:8730), --receiver URL (also check the watch receiver answers),
--code CODE (the setup code from the app's log; required while no account exists). Standard library only. It expects
an install whose .env sets none of the server's settings (.env.example's commented-out ones), as CI's.
Exits non-zero, listing what failed, if anything did.
"""
import argparse, datetime, http.cookiejar, json, re, sys, time, urllib.error, urllib.request

USER, PW = "smoke", "a long smoke test passphrase"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8730")
    ap.add_argument("--receiver")
    ap.add_argument("--code", default="")
    ap.add_argument("--phone-secret", help="make the first profile's own phone secret and write it to this file, for a "
                                           "signed upload to the receiver after (a fresh install has no shared one, #1103)")
    a = ap.parse_args()
    base = a.base.rstrip("/")
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    passed, failed = [], []

    def check(name, ok, detail=""):
        (passed if ok else failed).append(f"{name}{': ' + str(detail) if detail != '' else ''}")
        return ok

    def req(path, body=None, method=None, signed_in=True, root=None):
        """(status, headers, bytes). Changes carry the X-Sanguity header and this site's Origin, as the pages do."""
        h = {}
        if body is not None or method not in (None, "GET"):
            h = {"X-Sanguity": "1", "Origin": base, "Content-Type": "application/json"}
        root = root or base
        r = urllib.request.Request(root + path, data=None if body is None else json.dumps(body).encode(), headers=h, method=method)
        # A restarting app (or the proxy in front of it) refuses or resets one connection: wait for the app to answer
        # again and send the call once more (#1645). See fetch().
        return fetch((opener if signed_in else urllib.request.build_opener()).open, r,
                     body is None and method in (None, "GET", "HEAD"), root)

    try:
        # ---- pages and headers (nginx)
        st, h, body = req("/", signed_in=False)
        check("app page is served", st == 200 and b"<title>Sanguity" in body, st)
        page = body.decode("utf-8", "replace")
        check("pages send a content security policy", "default-src 'self'" in (h.get("Content-Security-Policy") or ""))
        check("pages can't be framed", h.get("X-Frame-Options") == "DENY")
        # install as a phone app (#56): the manifest and service worker, with their types and the pages' headers
        for path, kind in (("/manifest.webmanifest", "application/manifest+json"), ("/sw.js", "javascript"), ("/icons/icon-192.png", "image/png")):
            st, h, _ = req(path, signed_in=False)
            check(f"{path} is served as {kind}, not stored", st == 200 and kind in (h.get("Content-Type") or "")
                  and h.get("Cache-Control") == "no-store" and "default-src 'self'" in (h.get("Content-Security-Policy") or ""), (st, h.get("Content-Type")))
        # the fonts (#253): as woff2, kept by the browser for a year (each file's name has its version)
        st, h, body = req("/fonts/inter-v4.001-latin.woff2", signed_in=False)
        check("a font is served as woff2 with a long cache", st == 200 and body[:4] == b"wOF2" and h.get("Content-Type") == "font/woff2"
              and "max-age=31536000" in (h.get("Cache-Control") or "") and h.get("X-Content-Type-Options") == "nosniff", (st, h.get("Content-Type"), h.get("Cache-Control")))
        # the page's scripts joined into a few files (#1321), each kept a year: its name has a digest of its contents
        joined = re.findall(r'<script src="(js/joined-index-\d\.[0-9a-f]{12}\.js)" defer>', page)
        got = [req("/" + p, signed_in=False) for p in joined]
        if joined:   # (compose.yaml serves the checkout's own www/; check.yml compares every file of the released image)
            check("the page's scripts come joined, each as a script with a long cache", len(got) > 1 and all(
                st == 200 and len(b) > 1000 and "javascript" in (h.get("Content-Type") or "") and "immutable" in (h.get("Cache-Control") or "")
                and h.get("X-Content-Type-Options") == "nosniff" for st, h, b in got), [(p, g[0], g[1].get("Cache-Control")) for p, g in zip(joined, got)])
            st, h, _ = req("/js/joined-index-1.000000000000.js", signed_in=False)
            check("…one that isn't there isn't kept as missing", st == 404 and "immutable" not in (h.get("Cache-Control") or ""), (st, h.get("Cache-Control")))
        for old in ("/data.json", "/settings.json", "/files/demo-report.pdf", "/records/", "/watch/daily.json"):
            check(f"{old} is not served", req(old, signed_in=False)[0] == 404)

        # ---- nothing without signing in
        check("records need a session", req("/api/profiles/1/data", signed_in=False)[0] == 401)

        # ---- first-run setup with the code from the log
        st, _, body = req("/api/setup")
        needed = st == 200 and json.loads(body).get("needed")
        if needed:
            # (#1101) a fresh install has no records: nothing here for the first account to own
            check("a fresh install starts empty", json.loads(body).get("records") is False, body[:200])
            check("setup code given", bool(a.code), "" if a.code else "pass --code from `docker compose logs app`")
            st, _, body = req("/api/setup", {"code": a.code, "username": USER, "password": PW, "profile_name": "Smoke test", "demo": True})
            check("first account created with the setup code, and the demo profile asked for", st == 200, body[:200])
        else:
            st, _, body = req("/api/login", {"username": USER, "password": PW})
            check("signs in (already set up)", st == 200, body[:200])
        check("a cross-site change is refused", _cross_site(base) == 403)

        # ---- the account, its profiles and the demo records: a profile of its own on a fresh install (#1101), an
        # install set up before it (the upgrade job) has the demo as its build's profile
        st, _, body = req("/api/me")
        me = json.loads(body) if st == 200 else {}
        check("signed in as the new admin", st == 200 and me["user"]["username"] == USER and me["user"]["is_admin"], body[:200])
        profiles = me.get("profiles", [])
        check("owns its profiles", profiles and all(p["role"] == "owner" for p in profiles), profiles)
        shown = [p for p in profiles if p.get("demo")]
        if needed:
            own = [p for p in profiles if not p.get("demo")]
            check("setup made the person's own profile, and the demo beside it, labelled (#1101)",
                  len(own) == 1 and own[0]["name"] == "Smoke test" and len(shown) == 1 and shown[0]["name"] == "Demo (fictional)"
                  and profiles[0] is own[0], profiles)
            check("the person's own profile starts empty (#1101)", own and req(f"/api/profiles/{own[0]['id']}/data")[0] == 204)
        pid = (shown or profiles or [{"id": 1}])[0]["id"]
        st, h, body = req(f"/api/profiles/{pid}/data")
        data = json.loads(body) if st == 200 else {}
        check("demo records load", st == 200 and len(data.get("events", [])) > 100, st)
        check("records aren't cached", "no-store" in (h.get("Cache-Control") or ""))
        # each record's details come from .../details when it's opened (#217), at most 500 at a time: through nginx too
        ids, details, det_ok = [e["id"] for e in data.get("events", [])], {}, True
        for i in range(0, len(ids), 500):
            st, _, body = req(f"/api/profiles/{pid}/details?ids=" + ",".join(str(x) for x in ids[i:i + 500]))
            det_ok = det_ok and st == 200
            details.update(json.loads(body).get("details", {}) if st == 200 else {})
        check("records' details load when asked for, through nginx (#217)", det_ok and len(details) > 0, len(details))
        docs = [d["url"] for d in details.values() if isinstance(d, dict) and d.get("type") == "file" and d.get("url")]
        check("document links point at the API", docs and all(u.startswith(f"api/profiles/{pid}/documents/") for u in docs), docs[:2])
        if docs:
            st, h, body = req("/" + docs[0].split("#")[0])
            check("a document opens", st == 200 and body[:5] == b"%PDF-", st)
            check("documents can't run scripts or fetch elsewhere", "script-src 'none'" in (h.get("Content-Security-Policy") or "")
                  and "default-src 'none'" in (h.get("Content-Security-Policy") or ""))
            check("a document isn't reachable signed out", req("/" + docs[0].split("#")[0], signed_in=False)[0] == 401)
        check("watch data is served for the profile", req(f"/api/profiles/{pid}/watch")[0] in (200, 204))
        # backups take the receiver's data from its folder, mounted read-only (#227); the first account is an admin,
        # and the only one, so it needs no second factor yet
        st, _, body = req("/api/backups")
        watch = (json.loads(body).get("watch") or {}) if st == 200 else {}
        check("backups can see the watch receiver's folder", watch.get("visible") is True, (st, watch))
        # (#999, #1158) none of the server's settings is the environment's: the settings file is their source of truth;
        # only the container's own (RECEIVER_PORT, the published receiver port) are
        st, _, body = req("/api/settings/install")
        variables = (json.loads(body).get("variables") or {}) if st == 200 else {}
        set_here = sorted(k for k, v in variables.items() if v.get("from") == "environment" and not v.get("container"))
        check("none of the server's settings is set by the environment (#999, #1158)",
              st == 200 and len(variables) > 20 and not set_here, (st, set_here))

        # ---- an upload through nginx: one file far above the 64 KB every other API request is held to
        check("the import page is served", req("/import.html", signed_in=False)[0] == 200)
        check("the getting-started guide is served (#199)", req("/guide.html", signed_in=False)[0] == 200)
        st, _, body = req(f"/api/profiles/{pid}/uploads", method="POST")
        check("an upload starts", st == 200, body[:200])
        if st == 200:
            up = json.loads(body)["id"]
            big = b"date,test,value,unit\n" + b"2026-01-05,Hemoglobin,13.9,g/dL\n" * 32000   # about 1 MB, fictional
            r = urllib.request.Request(f"{base}/api/profiles/{pid}/uploads/{up}/files?path=smoke%2Flabs.csv", data=big, method="PUT",
                                       headers={"X-Sanguity": "1", "Origin": base, "Content-Type": "application/octet-stream"})
            try:
                with opener.open(r, timeout=60) as resp:
                    st, body = resp.status, resp.read()
            except urllib.error.HTTPError as e:
                st, body = e.code, e.read()
            check("a 1 MB file uploads through nginx", st == 200 and json.loads(body)["bytes"] == len(big), body[:200])
            st, _, body = req(f"/api/profiles/{pid}/uploads/{up}/finish", method="POST")
            check("the upload finishes", st == 200 and json.loads(body)["files"] == 1, body[:200])
            check("the upload is discarded", req(f"/api/profiles/{pid}/uploads/{up}", method="DELETE")[0] == 200)
        check("other API requests keep the 64 KB cap", req("/api/me/password", {"current": "x" * 100_000, "new": "y"})[0] == 413)

        # ---- (#1195) "What is this test?" links: the server has lab-test-pages.json (compose.yaml mounts it for a checkout)
        st, _, body = req("/api/lab-test-pages")
        check("the lab test pages load (#163, #1195)", st == 200 and len(json.loads(body).get("pages", [])) > 10, (st, body[:200]))
        st, _, body = req("/api/explanations")
        check("the explanations load (#1520)", st == 200 and len(json.loads(body).get("labs", [])) >= 5, (st, body[:200]))

        # ---- (#1195) a child's growth percentile in the visit summary: the server finds the page's growth tables in
        # this install's layout (the image keeps them in nginx's folder, a checkout's app has them mounted at /srv/www)
        st, _, body = req("/api/profiles", {"name": "Growth smoke (fictional)"})
        child = json.loads(body).get("id") if st == 200 else None
        if check("a profile for a fictional child is made", bool(child), body[:200]):
            day = lambda n: (datetime.date.today() + datetime.timedelta(days=n)).isoformat()
            check("its birth date and sex", req(f"/api/profiles/{child}/person", {"birthDate": day(-365 * 6), "sex": "female"}, method="PUT")[0] == 200)
            check("its height", req(f"/api/profiles/{child}/person/heights", {"date": day(-20), "cm": 116.0})[0] == 200)
            st, _, body = req(f"/api/profiles/{child}/summary/preview", {"sections": ["bmi"], "labs": [], "questions": ""})
            rows = ((json.loads(body).get("measures") or {}).get("bmi") or {}).get("rows", []) if st == 200 else []
            check("the visit summary gives the child's height percentile (#1195)",
                  any(r[1] == "Height" and r[3] for r in rows), (st, rows or body[:200]))
            check("the fictional child's profile is deleted again",
                  req(f"/api/profiles/{child}", {"confirm_name": "Growth smoke (fictional)"}, method="DELETE")[0] == 200)

        # ---- sign-out ends the session on the server
        if a.phone_secret:   # a profile's own phone secret, as Sources → Phone and watch makes one (#1103)
            first = (profiles or [{"id": 1}])[0]["id"]
            st, _, body = req(f"/api/profiles/{first}/watch/receiver/rotate", {})
            secret = json.loads(body).get("secret") if st == 200 else None
            if check("a phone secret is made for the first profile", bool(secret), st):
                with open(a.phone_secret, "w") as f:
                    f.write(secret)
        check("signs out", req("/api/logout", method="POST")[0] == 200)
        check("signed out for real", req("/api/me")[0] == 401)
        check("a wrong password is refused", req("/api/login", {"username": USER, "password": "not the password at all"})[0] == 401)

        if a.receiver:
            st = req("/healthz", signed_in=False, root=a.receiver.rstrip("/"))[0]   # (the same retry after a restart)
            check("watch receiver answers", st in (200, 204), st)
    except Exception as e:   # report what was caught so far instead of a bare traceback
        failed.append(f"stopped: {type(e).__name__}: {e}")

    for x in passed:
        print("ok    ", x)
    for x in failed:
        print("FAIL  ", x)
    print(f"\n{len(passed)} passed, {len(failed)} failed")
    sys.exit(1 if failed else 0)


def fetch(open_fn, request, safe, root, wait=None):
    """(status, headers, bytes) of one call, sent once more after the app at root answers again if a restart refused or
    reset it (a reset only for a read, may_retry). Any other failure, and any status, is returned as before."""
    for attempt in (1, 2):
        try:
            with open_fn(request, timeout=30) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()
        except (ConnectionError, urllib.error.URLError) as e:
            if attempt == 2 or not may_retry(e, safe):
                raise
            (wait or _wait_for)(root)


def may_retry(err, safe):
    """Whether a call that failed with err is sent once more: a refused connection always, a reset only for a read."""
    reason = err.reason if isinstance(err, urllib.error.URLError) else err
    return isinstance(reason, ConnectionRefusedError) or (safe and isinstance(reason, ConnectionResetError))


def _wait_for(base, seconds=60):
    """Wait until the app at base answers /api/healthz with a status below 500 (nginx answers 502 while the app is down,
    so a 5xx isn't an answer; a 404 is, as the receiver has no such path), or the time is up."""
    end = time.time() + seconds
    while time.time() < end:
        try:
            urllib.request.urlopen(base + "/api/healthz", timeout=5).close()
            return
        except urllib.error.HTTPError as e:
            if e.code < 500:
                return
            time.sleep(1)
        except OSError:
            time.sleep(1)


def _cross_site(base):
    """A change sent the way another site's page would: no X-Sanguity header, a foreign Origin."""
    r = urllib.request.Request(base + "/api/logout", data=b"{}", method="POST",
                               headers={"Origin": "https://evil.example", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        return e.code


if __name__ == "__main__":
    main()
