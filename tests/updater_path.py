#!/usr/bin/env python3
"""(#1598, #1971) Update now from outside, as an admin's page does it (check.yml's updater job, design §7 paths 1, 2 and 3;
#2023, deploy-test.yml's update of the release before, whichever version it runs). Stdlib only.

  python3 tests/updater_path.py --to 9.0.1 [--expect done|rolled_back] [--base URL]
        sign in (docker_smoke.py's account), turn the update check on, see Update now offered, press it for 9.0.1 and
        follow the run to its end: 0 when it ends as expected (done unless said: path 2's ends rolled_back)
  python3 tests/updater_path.py --to 0.4.1 --check [--base URL]
        the same, for a published release: the app asks GitHub now (Check now), again until it has found it
  python3 tests/updater_path.py --to 9.0.4 --start [--run-id-file PATH] [--base URL]
        sign in, turn the update check on, see Update now offered, press it and exit once accepted (path 3's stuck run
        stops the app and web, so the runner's mailbox is polled directly after)
  python3 tests/updater_path.py --stuck-words --to 9.0.4 --backup NAME [--base URL]
        sign in, check /api/me's update_ended and /api/settings/install/updates/run for a stuck run and its hand
        commands, and print the words an admin sees
  python3 tests/updater_path.py --signed-in [--base URL]
        sign in, then /api/me answers

Changes carry the X-Sanguity header and this site's Origin, as the pages do. While the app restarts on the new version
(or the old one again), a refused, reset or timed-out connection, and nginx's 502 or 503, are waited out; a 401 while
following (a rollback's restore signs everyone out) is answered by signing in again.
"""
import argparse, http.client, http.cookiejar, json, os, sys, time, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from docker_smoke import USER, PW, fetch, _wait_for  # noqa: E402

FOLLOW = 40 * 60   # seconds the run is followed at most (path 2's up may wait out its 20 minutes, then go back)
EVERY = 5
CHECK_TRIES, CHECK_WAIT = 20, 30   # --check: asked this often, this long apart (GitHub limits a runner's shared address)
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
        except (ConnectionError, TimeoutError, http.client.IncompleteRead, urllib.error.URLError):   # the app restarting (or Docker): waited out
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


def check_now(site, to):
    """(#2023) The page's Check now, until it has found `to`: True; False after CHECK_TRIES."""
    for i in range(CHECK_TRIES):
        st, got = site.req(UPDATES + "/check", {}, "POST")
        found = (got.get("updates") if isinstance(got, dict) else None) or {}
        if st == 200 and found.get("latest") == to and not found.get("problem"):
            print(f"the update check found {to}", flush=True)
            return True
        print(f"the update check ({st}) has {found.get('latest')}, not {to} yet: {found.get('problem') or ''}", flush=True)
        if i + 1 < CHECK_TRIES:
            time.sleep(CHECK_WAIT)
    return False


def start_update(site, to, run_id_file=None, check=False):
    st, _ = site.req("/api/settings/install/updates.check", {"value": True}, "PUT")
    if st != 200:
        print(f"the update check couldn't be turned on ({st})")
        return None
    if check:
        if not check_now(site, to):
            return None
        site.sign_in()   # Update now asks for a sign-in of the last few minutes, and the check may have taken longer
    st, got = site.req(UPDATES + "/oneclick")
    if st != 200 or not isinstance(got, dict) or got.get("available") is not True:
        print(f"Update now isn't offered ({st}): {(got or {}).get('why_not') if isinstance(got, dict) else got}")
        return None
    st, got = site.req(UPDATES + "/apply", {"version": to})
    if st != 202 or not isinstance(got, dict) or not got.get("run"):
        print(f"Update now was refused ({st}): {got}")
        return None
    run = got["run"]
    if run_id_file:
        with open(run_id_file, "w", encoding="utf-8") as f:
            f.write(run + "\n")
    print(f"run {run}: to {to}", flush=True)
    return run


def check_stuck_words(site, to, backup):
    st, me = site.req("/api/me")
    if st != 200 or not isinstance(me, dict):
        print(f"/api/me couldn't be read ({st})")
        return 1
    ended = me.get("update_ended")
    if not isinstance(ended, dict):
        print(f"/api/me has no update_ended: {me.get('update_ended')!r}")
        return 1
    msg = ended.get("message") or ""
    need = ("WHAT-HAPPENED.txt", "docker compose stop", f"restore --rollback /backups/{backup} --yes", "docker compose up -d")
    if ended.get("state") != "stuck" or ended.get("to") != to or ended.get("backup") != backup:
        print(f"unexpected update_ended: {ended!r}")
        return 1
    missing = [w for w in need if w not in msg]
    if missing:
        print(f"update_ended message missing {missing!r}: {msg!r}")
        return 1
    st, got = site.req(UPDATES + "/run")
    if st != 200 or not isinstance(got, dict):
        print(f"the run couldn't be read ({st})")
        return 1
    run = got.get("run") or {}
    if run.get("state") != "stuck" or run.get("to") != to or run.get("backup") != backup or run.get("message") != msg:
        print(f"unexpected run state on Settings > Install: {got!r}")
        return 1
    if got.get("freeze") is not None:
        print(f"freeze is still on after stuck run: {got['freeze']!r}")
        return 1
    print(f"The update to Sanguity {ended['to']} failed, and so did going back. Sanguity may not be running as it should. {msg}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8730")
    ap.add_argument("--to", help="the version Update now installs")
    ap.add_argument("--backup", help="the backup archive basename expected for --stuck-words")
    ap.add_argument("--run-id-file", help="write the started run id here")
    ap.add_argument("--check", action="store_true", help="ask GitHub for the release before pressing Update now")
    what = ap.add_mutually_exclusive_group()
    what.add_argument("--signed-in", action="store_true")
    what.add_argument("--start", action="store_true", help="start the update and exit without polling")
    what.add_argument("--stuck-words", action="store_true", help="verify the stuck run words on /api/me and Settings > Install")
    ap.add_argument("--expect", choices=("done", "rolled_back"), default="done", help="how the run must end")
    a = ap.parse_args()
    if a.stuck_words:
        if not a.to or not a.backup:
            ap.error("--stuck-words requires --to and --backup")
    elif not a.signed_in and not a.to:
        ap.error("--to is required")
    site = Site(a.base)
    site.sign_in()
    if a.signed_in:
        st, _ = site.req("/api/me")
        print(f"/api/me: {st}")
        return 0 if st == 200 else 1
    if a.stuck_words:
        return check_stuck_words(site, a.to, a.backup)
    run = start_update(site, a.to, a.run_id_file, a.check)
    if run is None:
        return 1
    if a.start:
        return 0
    return follow(site, run, a.expect)


if __name__ == "__main__":
    sys.exit(main())
