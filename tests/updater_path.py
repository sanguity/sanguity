#!/usr/bin/env python3
"""(#1598) Update now from outside, as an admin's page does it (check.yml's updater job, design §7 paths 1 and 2).
Stdlib only.

  python3 tests/updater_path.py --to 9.0.1 [--expect done|rolled_back] [--base URL]
        sign in (docker_smoke.py's account), turn the update check on, see Update now offered, press it for 9.0.1 and
        follow the run to its end: 0 when it ends as expected (done unless said: path 2's ends rolled_back)
  python3 tests/updater_path.py --signed-in [--base URL]
        sign in, then /api/me answers

Changes carry the X-Sanguity header and this site's Origin, as the pages do. While the app restarts on the new version
(or the old one again), a refused or reset connection, and nginx's 502 or 503, are waited out; a 401 while following
(a rollback's restore signs everyone out) is answered by signing in again.
"""
import argparse, http.cookiejar, json, os, sys, time, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from docker_smoke import USER, PW, fetch, _wait_for  # noqa: E402

FOLLOW = 40 * 60   # seconds the run is followed at most (path 2's up may wait out its 20 minutes, then go back)
EVERY = 5
ENDINGS = ("done", "rolled_back", "failed", "cancelled", "stuck")
UPDATES = "/api/settings/install/updates"


class Site:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def req(self, path, body=None, method=None):
        """(status, the answer as JSON or None). A read the app's restart refused or reset is sent once more after it
        answers again (docker_smoke.fetch)."""
        h = {}
        if body is not None or method not in (None, "GET"):
            h = {"X-Sanguity": "1", "Origin": self.base, "Content-Type": "application/json"}
        r = urllib.request.Request(self.base + path, data=None if body is None else json.dumps(body).encode(), headers=h,
                                   method=method)
        st, _, data = fetch(self.opener.open, r, body is None and method in (None, "GET"), self.base)
        try:
            return st, json.loads(data)
        except ValueError:
            return st, None

    def sign_in(self, again=False):
        """Signed in: True; else, again, False (the caller tries later); else the script stops, saying why."""
        st, got = self.req("/api/login", {"username": USER, "password": PW})
        if st != 200 and not again:
            sys.exit(f"couldn't sign in ({st})")
        return st == 200


def follow(site, run, expect="done"):
    """The run, polled every EVERY seconds for at most FOLLOW: each new state and stage printed; at its end, 0 when it
    ended as expect says, else its state and message printed and 1."""
    end, said = time.time() + FOLLOW, None
    while time.time() < end:
        try:
            st, got = site.req(UPDATES + "/run")
            if st == 401:   # (a rollback's restore signs everyone out) signed in again, then asked again
                print("signed out: signing in again", flush=True)
                if not site.sign_in(again=True):
                    time.sleep(EVERY)
                continue
        except (ConnectionError, urllib.error.URLError):   # the app restarting: waited out
            _wait_for(site.base)
            continue
        if st in (502, 503):
            time.sleep(EVERY)
            continue
        if st != 200 or not isinstance(got, dict):
            print(f"the run couldn't be read ({st})")
            return 1
        r = got.get("run") or {}
        if r.get("run") == run and (r.get("state"), r.get("stage")) != said:
            said = (r.get("state"), r.get("stage"))
            print(f"{said[0]}: {said[1] or ''}", flush=True)
        if r.get("run") == run and r.get("state") in ENDINGS:
            print(f"ended {r['state']}: {r.get('message')}")
            return 0 if r["state"] == expect else 1
        time.sleep(EVERY)
    print(f"the run didn't end within {FOLLOW // 60} minutes")
    return 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8730")
    what = ap.add_mutually_exclusive_group(required=True)
    what.add_argument("--to", help="the version Update now installs")
    what.add_argument("--signed-in", action="store_true")
    ap.add_argument("--expect", choices=("done", "rolled_back"), default="done", help="how the run must end")
    a = ap.parse_args()
    site = Site(a.base)
    site.sign_in()
    if a.signed_in:
        st, _ = site.req("/api/me")
        print(f"/api/me: {st}")
        return 0 if st == 200 else 1
    st, _ = site.req("/api/settings/install/updates.check", {"value": True}, "PUT")
    if st != 200:
        print(f"the update check couldn't be turned on ({st})")
        return 1
    st, got = site.req(UPDATES + "/oneclick")
    if st != 200 or not isinstance(got, dict) or got.get("available") is not True:
        print(f"Update now isn't offered ({st}): {(got or {}).get('why_not') if isinstance(got, dict) else got}")
        return 1
    st, got = site.req(UPDATES + "/apply", {"version": a.to})
    if st != 202 or not isinstance(got, dict) or not got.get("run"):
        print(f"Update now was refused ({st}): {got}")
        return 1
    print(f"run {got['run']}: to {a.to}", flush=True)
    return follow(site, got["run"], a.expect)


if __name__ == "__main__":
    sys.exit(main())
