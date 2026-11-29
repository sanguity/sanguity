#!/usr/bin/env python3
"""Smoke test of a running install under a URL base, through nginx and on built-in HTTPS (#1178): what CI's
release-image job checks of the released image started with URL_BASE=/sanguity and a self-signed certificate.

  python3 tests/url_base_smoke.py --web http://127.0.0.1:8750 --https https://127.0.0.1:8453 --cafile cert.pem \
      --base /sanguity --code "$(cat data/setup-code.txt)"

For each listener given (--web: the image's nginx under docker/web.py; --https: the app's own HTTPS port): / and the
base without its slash are sent to <base>/; pages, styles, scripts, fonts, icons, the manifest and the service worker
are served under the base with the pages' headers (the worker's scope is the base: it's served at <base>/sw.js, and
the manifest's scope and start are the folder it's in); sign-in under the base, a change without the X-Sanguity header
refused, the API's headers; a share link and a calendar feed made and opened under the base; the most a sign-in may
send (413) and a page's methods (405). --code: the setup code, while no account exists (the first listener sets up).
Standard library only. Exits non-zero, listing what failed, if anything did.
"""
import argparse, http.cookiejar, json, ssl, sys, urllib.error, urllib.parse, urllib.request

USER, PW = "smoke", "a long smoke test passphrase"
PAGE_HEADERS = {"Cache-Control": "no-store", "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--web", help="nginx's address, such as http://127.0.0.1:8750")
    ap.add_argument("--https", help="built-in HTTPS's address, such as https://127.0.0.1:8453")
    ap.add_argument("--cafile", help="the self-signed certificate, to trust it (checked: name and chain)")
    ap.add_argument("--base", default="/sanguity")
    ap.add_argument("--code", default="")
    a = ap.parse_args()
    if not (a.web or a.https):
        ap.error("give --web, --https or both")
    tls = ssl.create_default_context(cafile=a.cafile) if a.cafile else ssl.create_default_context()
    base = "/" + a.base.strip("/")
    passed, failed = [], []

    def check(name, ok, detail=""):
        (passed if ok else failed).append(f"{name}{': ' + str(detail) if detail != '' else ''}")
        return ok

    code = a.code
    for label, origin in (("nginx", a.web), ("HTTPS", a.https)):
        if not origin:
            continue
        origin = origin.rstrip("/")
        jar = http.cookiejar.CookieJar()
        handlers = [urllib.request.HTTPSHandler(context=tls), urllib.request.HTTPCookieProcessor(jar)]
        opener = urllib.request.build_opener(NoRedirect, *handlers)
        bare = urllib.request.build_opener(NoRedirect, urllib.request.HTTPSHandler(context=tls))

        def req(path, body=None, method=None, headers=None, raw=None, signed_in=True):
            """(status, headers, bytes) of origin + path. Changes carry X-Sanguity and this site's Origin, as the pages
            do, unless headers says otherwise."""
            h = {}
            if body is not None or raw is not None or method not in (None, "GET", "HEAD"):
                h = {"X-Sanguity": "1", "Origin": origin, "Content-Type": "application/json"}
            h.update(headers or {})
            data = raw if raw is not None else None if body is None else json.dumps(body).encode()
            r = urllib.request.Request(origin + path, data=data, headers={k: v for k, v in h.items() if v is not None}, method=method)
            try:
                with (opener if signed_in else bare).open(r, timeout=30) as resp:
                    return resp.status, resp.headers, resp.read()
            except urllib.error.HTTPError as e:
                return e.code, e.headers, e.read()

        def name(text):
            return f"{label}: {text}"

        try:
            # ---- redirects to <base>/
            for path in ("/", base, base + "?x=1"):
                st, h, _ = req(path, signed_in=False)
                where = urllib.parse.urljoin(origin + path, h.get("Location") or "")
                want = origin + base + "/" + ("?x=1" if "?" in path else "")
                check(name(f"{path} is sent to {base}/"), st in (301, 302, 307, 308) and where == want, (st, h.get("Location")))

            # ---- pages and their files under the base, with the pages' headers
            st, h, body = req(base + "/", signed_in=False)
            check(name(f"{base}/ is the app page"), st == 200 and b"<title>Sanguity" in body, st)
            check(name("pages send a content security policy"), "default-src 'self'" in (h.get("Content-Security-Policy") or ""))
            check(name("pages send nginx.conf's headers"), all(h.get(k) == v for k, v in PAGE_HEADERS.items()),
                  {k: h.get(k) for k in PAGE_HEADERS})
            for page in ("login.html", "setup.html", "share.html", "settings.html"):
                check(name(f"{base}/{page} is served"), req(f"{base}/{page}", signed_in=False)[0] == 200)
            for path, kind in (("/css/app.css", "text/css"), ("/js/pwa.js", "javascript"), ("/icons/icon-192.png", "image/png"),
                               ("/fonts/inter-v4.001-latin.woff2", "font/woff2"), ("/manifest.webmanifest", "application/manifest+json"),
                               ("/sw.js", "javascript")):
                st, h, body = req(base + path, signed_in=False)
                check(name(f"{base}{path} is served as {kind}"), st == 200 and kind in (h.get("Content-Type") or "") and len(body) > 0,
                      (st, h.get("Content-Type")))
                if path == "/manifest.webmanifest" and st == 200:
                    m = json.loads(body)
                    check(name("the manifest's scope and start are its folder (the base)"),
                          m.get("scope") == "./" and m.get("start_url") == "./", (m.get("scope"), m.get("start_url")))
                if path == "/sw.js":
                    # a worker's widest scope is its own folder: <base>/, unless a header widens it (none may)
                    check(name("the service worker's scope is the base (no Service-Worker-Allowed)"),
                          st == 200 and h.get("Service-Worker-Allowed") is None and h.get("Cache-Control") == "no-store")
            st, _, body = req(base + "/index.html", signed_in=False)
            check(name("the page loads its scripts and styles by relative paths (so under the base)"),
                  st == 200 and b'src="js/' in body and b'src="/' not in body and b'href="/' not in body)
            check(name("a path that isn't the app's is 404"), req(base + "/data.json", signed_in=False)[0] == 404)

            # ---- sign-in under the base
            check(name("records need a session"), req(base + "/api/profiles/1/data", signed_in=False)[0] == 401)
            st, _, body = req(base + "/api/setup")
            if st == 200 and json.loads(body).get("needed"):
                check(name("setup code given"), bool(code), "" if code else "pass --code")
                st, _, body = req(base + "/api/setup", {"code": code, "username": USER, "password": PW, "profile_name": "Smoke test", "demo": True})
                check(name("first account made under the base, with the demo profile"), st == 200, body[:200])
            else:
                st, h, body = req(base + "/api/login", {"username": USER, "password": PW})
                check(name("signs in under the base"), st == 200, body[:200])
                cookies = h.get_all("Set-Cookie") or []
                if origin.startswith("https:"):
                    check(name("the session cookie is __Host- and Secure, at /"),
                          any(c.startswith("__Host-sg_session") and "Secure" in c and "Path=/;" in c for c in cookies), cookies)
                else:
                    check(name(f"the session cookie is at {base}/"), any(c.startswith("sg_session") and f"Path={base}/" in c for c in cookies), cookies)
            st, h, body = req(base + "/api/me")
            me = json.loads(body) if st == 200 else {}
            check(name("signed in"), st == 200 and me.get("user", {}).get("username") == USER, (st, body[:120]))
            check(name("the API's headers under the base"), st == 200 and h.get("Cache-Control") == "no-store"
                  and h.get("X-Frame-Options") == "DENY" and h.get("X-Content-Type-Options") == "nosniff"
                  and h.get("X-Robots-Tag") == "noindex, nofollow", {k: h.get(k) for k in ("Cache-Control", "X-Frame-Options", "X-Robots-Tag")})
            st, _, _ = req(base + "/api/logout", method="POST", headers={"X-Sanguity": None})
            check(name("a change without the X-Sanguity header is refused"), st == 403, st)
            st, _, _ = req(base + "/api/logout", method="POST", headers={"Origin": "https://evil.example"})
            check(name("a change from another site is refused"), st == 403, st)
            check(name("still signed in after both"), req(base + "/api/me")[0] == 200)

            # ---- a share link and a calendar feed, made and opened under the base
            pid = next((p["id"] for p in me.get("profiles", []) if p.get("demo")), None) or (me.get("profiles") or [{"id": 1}])[0]["id"]
            st, _, body = req(f"{base}/api/profiles/{pid}/links", {"sections": ["visits"], "hours": 1})
            made = json.loads(body) if st == 200 else {}
            check(name("a share link is made"), st == 200 and made.get("path", "").startswith("share.html#"), (st, body[:200]))
            if made:
                link = urllib.parse.urljoin(made.get("base") or origin + base + "/", made["path"])
                check(name("the link is under the base"), link.startswith(origin + base + "/share.html#"), link)
                st, _, _ = req(urllib.parse.urlsplit(link).path, signed_in=False)
                check(name("the link's page opens"), st == 200, st)
                st, h, body = req(base + "/api/share/view", {"token": link.split("#", 1)[1]}, signed_in=False)
                check(name("the link's view answers under the base, with no session"), st == 200 and b"visits" in body
                      and h.get("Cache-Control") == "no-store", (st, body[:120]))
                st, _, _ = req(base + "/api/share/view", raw=b"x" * 2048, signed_in=False)
                check(name("a share view sending more than 1 KB is refused (413)"), st == 413, st)
                lid = made.get("link", {}).get("id")
                check(name("the link is revoked"), lid is not None and req(f"{base}/api/profiles/{pid}/links/{lid}", method="DELETE")[0] == 200)
            st, _, body = req(f"{base}/api/profiles/{pid}/calendar", {"details": "minimal"})
            if st == 409:   # one per person and profile: the other listener made it (same account), so a new address
                st, _, body = req(f"{base}/api/profiles/{pid}/calendar/rotate", {})
            feed = json.loads(body) if st == 200 else {}
            check(name("a calendar feed is made"), st == 200 and feed.get("path", "").startswith(f"api/profiles/{pid}/calendar.ics?token="), (st, body[:200]))
            if feed:
                url = urllib.parse.urljoin(feed.get("base") or origin + base + "/", feed["path"])
                check(name("the feed's address is under the base"), url.startswith(origin + base + "/api/"), url.split("?")[0])
                st, h, body = req(urllib.parse.urlsplit(url).path + "?" + urllib.parse.urlsplit(url).query, signed_in=False)
                check(name("the feed opens with no session, as iCalendar"), st == 200 and body.startswith(b"BEGIN:VCALENDAR")
                      and "text/calendar" in (h.get("Content-Type") or ""), (st, h.get("Content-Type")))
                check(name("the feed's links back are under the base"), b"\nURL:" not in body
                      or ("\nURL:" + origin + base + "/").encode() in body.replace(b"\r\n ", b"").replace(b"\r\n", b"\n"))
                st, _, _ = req(urllib.parse.urlsplit(url).path + "?" + urllib.parse.urlsplit(url).query, method="POST", raw=b"", signed_in=False)
                check(name("the feed takes GET only (nginx's 403, the app's 405)"), st in (403, 405), st)

            # ---- the most a request may send, and a page's methods
            big = b'{"username": "' + b"x" * 100_000 + b'"}'
            st, _, _ = req(base + "/api/login", raw=big, signed_in=False)
            check(name("a sign-in past 64 KB is refused (413)"), st == 413, st)
            st, _, _ = req("/api/login", raw=big, signed_in=False)
            check(name("so is one without the base (413 or 404)"), st in (404, 413), st)
            st, _, _ = req(base + "/index.html", method="POST", raw=b"", signed_in=False)
            check(name("a page takes GET and HEAD only (405)"), st == 405, st)

            st, h, _ = req(base + "/api/logout", method="POST")
            check(name("signs out"), st == 200, st)
            check(name("signed out for real"), req(base + "/api/me")[0] == 401)
            code = ""   # set up by now: the next listener signs in
        except Exception as e:   # report what was caught so far instead of a bare traceback
            failed.append(f"{label}: stopped: {type(e).__name__}: {e}")

    for x in passed:
        print("ok    ", x)
    for x in failed:
        print("FAIL  ", x)
    print(f"\n{len(passed)} passed, {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
