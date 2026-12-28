#!/usr/bin/env python3
"""Make what the app tests sign in with on a throwaway install, which the demo seed (demo/generate.py) doesn't: an
admin, a member (an editor) and a viewer, each with a one-time password; a second profile; a share link; and a phone
(watch) secret. Prints them all. For a development install only: never the shared dev install or a real one.

    python3 tools/app_test_accounts.py DATA_DIR [--key-file F] [--records DIR] [--watch-file F]

DATA_DIR is the install's data folder (SANGUITY_DATA). The other three paths come from it as .proofmark.toml's
[app_test] start lays them out, so they needn't be repeated: the key at dev-keys/<the same folders>/data_key beside
dev-data/ (dev-data/app-test -> dev-keys/app-test/data_key; CONTRIBUTING.md's dev-data -> dev-keys/data_key), the
records at DATA_DIR/records and the watch summary at DATA_DIR/watch/daily.json. Each can be given instead; a data
folder outside dev-data/ needs --key-file.

Run it after the seed, before or while the app runs (the seed's records become profile 1 here as at the app's first
start). The admin is the install's first account, so first-run setup is done and the setup code isn't needed; with
an account made in the browser first, the admin is given the profiles anyway. It reuses server.manage's create-user,
share and create-profile, so it's logged as the command line's, as they are.

Run again, it says what's there and makes nothing twice. A one-time password, a share link's token and a phone
secret are shown only when they're made (the install keeps only hashes, and the app shows a secret once): for new
ones, seed again.

It's a script rather than a server.manage command because the server reads the SANGUITY_* paths as it's imported:
this sets them from DATA_DIR first. And it makes a known set of accounts that no real install should have.
"""
import argparse, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

ACCOUNTS = (("admin", None), ("member", "editor"), ("viewer", "viewer"))   # (username, its role on the first profile)
SECOND = "Second profile"
LINK_LABEL = "App test link"
LINK_HOURS = 7 * 24
AGAIN = "seed again for new ones"


def paths(data, key_file=None, records=None, watch_file=None):
    """The four SANGUITY_* paths for the data folder data, each from it unless given (see the module's words)."""
    data = os.path.abspath(data)
    if key_file is None:
        parts = data.split(os.sep)
        if "dev-data" not in parts:
            sys.exit(f"{data} isn't under a dev-data folder, so where its key is can't be told: give --key-file.")
        i = len(parts) - 1 - parts[::-1].index("dev-data")
        key_file = os.sep.join(parts[:i] + ["dev-keys"] + parts[i + 1:] + ["data_key"])
    return {"SANGUITY_DATA": data, "SANGUITY_KEY_FILE": key_file,
            "SANGUITY_RECORDS": records or os.path.join(data, "records"),
            "SANGUITY_WATCH_FILE": watch_file or os.path.join(data, "watch", "daily.json")}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Make the app tests' accounts, a second profile, a share link and a phone "
                                             "secret on a throwaway install, and print them.")
    ap.add_argument("data", metavar="DATA_DIR", help="the install's data folder (SANGUITY_DATA)")
    ap.add_argument("--key-file", help="SANGUITY_KEY_FILE (default: dev-keys/... beside dev-data/, with data_key)")
    ap.add_argument("--records", help="SANGUITY_RECORDS (default: DATA_DIR/records)")
    ap.add_argument("--watch-file", help="SANGUITY_WATCH_FILE (default: DATA_DIR/watch/daily.json)")
    a = ap.parse_args(argv)
    os.environ.update(paths(a.data, a.key_file, a.records, a.watch_file))   # before the server is imported: it reads them then
    sys.path.insert(0, ROOT)
    from server import atrest, db as dbm, profiles as prof

    atrest.keep_private(walk=False)   # as server.manage: what it makes is the app's user's alone
    dbm.init()
    db = dbm.connect()
    try:
        prof.check_folders(db)
        atrest.check_key(db)   # (makes the key on a new install, as the app's start does)
        atrest.load_pepper(db)
        _make(db)
    finally:
        db.close()


def _make(db):
    from server import activity, db as dbm, manage, profiles as prof, settings, share_links as links, watch_keys
    if (kept := settings.keep_record_names(db)):   # as server.manage does before a command that writes
        print(settings.kept_record_names_said(kept), file=sys.stderr, flush=True)
    prof.bootstrap(db)   # the seed's records into profile 1, as the app's first start (a no-op once there are profiles)

    users, said = {}, {}
    for name, _ in ACCOUNTS:
        u = db.execute("SELECT * FROM users WHERE username=?", (name,)).fetchone()
        if u is None:
            _, pw, _ = manage.create_user(db, name, admin=name == "admin")
            u = db.execute("SELECT * FROM users WHERE username=?", (name,)).fetchone()
            said[name] = f"one-time password: {pw}"
        else:
            said[name] = f"already there (its one-time password isn't kept: {AGAIN})"
        users[name] = u
    admin = users["admin"]

    first = db.execute("SELECT MIN(id) FROM profiles").fetchone()[0]
    made = set()
    if first is None:   # no seed: a profile of its own in place of the setup build's
        first = manage.create_profile(db, "App test", admin)
        made.add(first)
    second = db.execute("SELECT MIN(id) FROM profiles WHERE name=? AND id<>?", (SECOND, first)).fetchone()[0]
    if second is None:
        second = manage.create_profile(db, SECOND, admin)
        made.add(second)
    for pid in (first, second):
        manage.share(db, pid, admin, "owner")   # (no change, and nothing logged, when it's theirs already)
    for name, role in ACCOUNTS:
        if role:
            manage.share(db, first, users[name], role)

    link = next((l for l in links.listing(db, first) if l["label"] == LINK_LABEL and l["state"] == "active"), None)
    if link:
        link_said = (f"one already there, \"{LINK_LABEL}\" (its token isn't kept: {AGAIN}, or make one on Profile → "
                     "Sharing as admin)")
    else:
        sections = [s["id"] for s in links.offered(db, first, admin["id"])]
        label, scope = links.clean(LINK_LABEL, sections, [], None, None, LINK_HOURS)
        with dbm.transaction(db):
            token, lid = links.create(db, first, admin, label, scope, LINK_HOURS)
            activity.log(db, "link", profile_id=first, actor=activity.COMMAND_LINE,
                         detail={"change": "create", "link": lid, "label": label, "sections": scope["sections"], "labs": 0,
                                 "from": None, "to": None, "hours": LINK_HOURS})
        link_said = f"/share.html#{token}"

    if watch_keys._row(db, first):
        secret_said = f"already there (it's shown only when it's made: {AGAIN}, or make a new one on Sources as admin)"
    else:
        with dbm.transaction(db):
            secret = watch_keys.rotate(db, first, admin["id"])
            activity.log(db, "watch.secret", profile_id=first, detail={"rotated": False}, actor=activity.COMMAND_LINE)
        watch_keys.publish(db)
        secret_said = secret

    names = dict(db.execute("SELECT id, name FROM profiles WHERE id IN (?, ?)", (first, second)).fetchall())
    print("Accounts (each changes its one-time password at first sign-in):")
    roles = {"admin": f"admin, owner of profiles {first} and {second}", "member": f"editor of profile {first}",
             "viewer": f"viewer of profile {first}"}
    for name, _ in ACCOUNTS:
        print(f"  {name:<7} {roles[name]:<36} {said[name]}")
    print("Profiles:")
    for pid in (first, second):
        print(f'  {pid} "{names[pid]}"' + ("  made now" if pid in made else ""))
    print(f"Share link (profile {first}, every section it offers, {LINK_HOURS // 24} days): {link_said}")
    print(f"Phone secret (profile {first}, for the watch receiver): {secret_said}")


if __name__ == "__main__":
    main()
