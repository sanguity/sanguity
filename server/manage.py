"""Command-line administration, for recovery and scripting. In Docker:  docker compose exec app python -m server.manage ...

  list                                   accounts, profiles and who has which role
  create-user USERNAME [--admin]         new account with a one-time password (changed at first sign-in); the
                                         install's first, with --admin, owns the profiles nobody has access to
  reset-password USERNAME [--enable]     new one-time password; signs the account out everywhere
                                         (--enable also turns a disabled account back on)
  share PROFILE_ID USERNAME ROLE         give an account owner, editor or viewer access (or change it)
  create-profile NAME USERNAME           a new, empty profile owned by USERNAME (prints its number)
  link-build PROFILE_ID                  load the setup build (your exports via sources.json) into a profile, and keep
                                         it updated on every rebuild (for after the build's profile was deleted)
  import PROFILE_ID DIR|EXPORT.zip [--yes]
                                         load DIR/data.json (and settings.json), or an export from Sharing → Export everything,
                                         into a profile, replacing its records and settings: when it has any, after a typed yes. In
                                         Docker the path is the container's: a zip in the backups folder is /backups/NAME.zip
  import-apple-health PROFILE_ID PATH    load an iPhone's Health export (the zip from Export All Health Data, or its
                                         export.xml) as the profile's watch and scale summary; a later export
                                         replaces the days and workouts it overlaps
  sync                                   re-import the setup build into the profiles linked to it
  backup [DEST] [--keep N]               write a backup archive (default folder: /backups in Docker), keeping the
                                         newest N there; safe while the app runs
  remove-user USERNAME [--hand-to NAME] [--force]
                                         delete an account for good; profiles it alone owned go to NAME (or, with
                                         --force, are left without an owner)
  disable-2fa USERNAME                   turn off someone's two-factor sign-in, authenticator app and passkeys (lost
                                         phone and recovery codes); signs them out everywhere
  reencrypt                              with the app stopped, after adding a key (setup new-key): re-encrypt everything
                                         the app keeps with it (starting the app does this too); the watch receiver
                                         re-encrypts its own files when it restarts, and the old key can be removed
                                         only after both (it says whether the receiver's still need it)
  lab-names [--profile ID] [--names] [--json]
                                         each lab name as the records have it, with its units, LOINC codes, how many
                                         results and the test Labs charts it as, then names that are likely one test
                                         (to match in the app, or to send for lab-aliases.json), then the names not in
                                         Sanguity's list with the name Labs shows each by, most results first (#1336);
                                         no values, dates, sources or notes, and profiles by number (--names: their
                                         names too). Read-only, safe while the app runs
  demo reset                             (demo mode only: SANGUITY_DEMO=1) make the demo again now, its records ending today, as its nightly reset does; safe while the app runs
  version                                the version this server runs, as the app's menu says it, and whether this
                                         install is ready for 0.5.0 (read-only)
  verify ARCHIVE                         check a backup is complete and undamaged
  check ARCHIVE                          restore a backup into a temporary folder beside it, compare it with what it
                                         says it holds, then delete the copy (the Admin page's Check a backup); safe
                                         while the app runs: the live data isn't touched
  offsite status|send|list               off-site copies (#156): how they stand; send the newest backup now; list the
                                         copies at the storage. While the app runs, it does it, and this waits
  offsite check NAME|fetch NAME          download one copy and check it as Check a backup does, or bring it back into
                                         the backups folder as an ordinary backup
  oidc-only off                          turn off Settings → Install → Accounts and sign-in → Sign-in provider's "Sign in with OIDC
                                         only", so passwords and passkeys sign in again (a provider that keeps everyone out)
  secrets-rebind                         (#1553) the environment's OIDC_CLIENT_SECRET and OUTBOUND_PROXY_PASSWORD each go
                                         only to the issuer or proxy they were first sent to, whatever their value: this
                                         clears both, so each goes to the one in force at its next use (after moving the
                                         provider or the proxy on purpose); says what it cleared, in Install activity too
  config show                            the server's settings: each one's value, and whether an admin saved it
                                         in the app (or in Settings → Install, applied at start: data/server-settings.json,
                                         #1121) or it's the default (#1006); the settings file is their one source of
                                         truth, and the environment sets none of them (#1158)
  config set SETTING VALUE               save a value for a setting (its name, like SESSION_DAYS, COOKIE_SECURE or
                                         sync.staleDays), checked as the page checks it, in the running app within
                                         seconds; one that needs a restart (like HASH_PARALLEL) at the next start
  config reset SETTING|--all             take away the value saved in the app for a setting (its name, like
                                         SESSION_DAYS or sync.staleDays), or for all of them: each goes back to its
                                         default, in the running app within seconds. With
                                         SANGUITY_SAVED_SETTINGS=off in the app's environment, they're left out at
                                         start instead, until it's taken away (README, The server's settings).
                                         A setting that needs a restart (like UPLOAD_MAX_FILE_MB, FORWARDED_ALLOW_IPS
                                         or TZ; --all includes them) goes back to its default at the app's next start
                                         (#1121): the way back when one it can't start or work with was saved
  restore ARCHIVE [--yes] [--unsealed]   replace the records (the database, profiles and setup build) with a backup's,
                                         keeping today's accounts, access, cycle tracking and server settings, everyone
                                         signed out (#917, #964, #1005); the app must be stopped:
                                         docker compose run --rm --no-deps app python -m server.manage restore ...
                                         The phone and watch data in it goes to the receiver, which puts it back when
                                         it next starts (#227). A backup without a seal (an earlier version
                                         made it, or the key couldn't be read) is restored only after a typed yes,
                                         or with --unsealed
                                         One stopped part-way (the power, a kill) is started again: it first puts
                                         back what was here
  restore --put-back [--yes]             after a restore that was stopped part-way: put back what was here before it
  restore --rollback ARCHIVE [--yes]     put back the backup a one-click update made just before it, as it was
                                         (today's data moved aside, everyone signed out): only that backup, sealed
                                         as every one the update makes is, while its update is under way (#1598)
  update --end [--yes]                   end a one-click update that never finished (one the updater's runner took
                                         and left, holding every change): marked failed, the freeze lifted (in the
                                         running app within seconds), its files cleared from the updater's folder,
                                         after a typed yes; never while it showed a sign of life in the last 15
                                         minutes (30 once it applies or goes back), nor while a sign in the updater's
                                         folder can't be read or the folder isn't there (#1598)
"""
import datetime, errno, json, os, sys, time, zipfile

if __name__ == "__main__":   # as __main__.refuse_phone_mode, before the app is imported: a backup made so would lack its seal
    from . import config
    if config.PHONE:
        from . import phone
        sys.exit(phone.SERVER_SAID)

from . import accounts, activity, atrest, bidi, backup, config, crypto, db as dbm, demo, doccat, export, main, notify, oidc, profiles as prof, records, security as sec, server_settings, settings, uploads, watch_store


APPLE_HEALTH_MAX_BYTES = 16 * 2**30   # export.xml, unzipped: far above a decade of a watch's records


def _apple_health_xml(path, tmp):
    """The export.xml to read: PATH itself, or the one entry of that name in the zip, copied into tmp. Nothing
    else in the zip is unpacked, and a zip with an unsafe entry name or an oversized export.xml is refused."""
    if not zipfile.is_zipfile(path):
        return path
    with zipfile.ZipFile(path) as zf:
        found = None
        for i in zf.infolist():
            name, parts = i.filename, i.filename.split("/")
            if ("\\" in name or name.startswith("/") or ":" in parts[0] or ".." in parts
                    or "" in parts[:-1] or (not i.is_dir() and parts[-1] == "")):
                raise ValueError(f"unexpected entry in the zip: {name}")
            if not i.is_dir() and parts[-1] == "export.xml" and len(parts) <= 2:
                if found:
                    raise ValueError("this zip holds more than one export.xml")
                found = i
        if not found:
            raise ValueError("this zip has no export.xml: it isn't an Apple Health export")
        if found.file_size > APPLE_HEALTH_MAX_BYTES:
            raise ValueError(f"export.xml is more than {APPLE_HEALTH_MAX_BYTES // 2**30} GB unpacked")
        out, n = os.path.join(tmp, "export.xml"), 0
        with zf.open(found) as src, open(out, "wb") as dst:
            while chunk := src.read(1 << 20):
                n += len(chunk)
                if n > APPLE_HEALTH_MAX_BYTES:   # the size in the zip's directory can be wrong
                    raise ValueError(f"export.xml is more than {APPLE_HEALTH_MAX_BYTES // 2**30} GB unpacked")
                dst.write(chunk)
        return out


def import_apple_health(db, pid, path):
    """Parse an Apple Health export and save it as the profile's watch summary. Returns (stored, warnings)."""
    from .importers import apple_health
    with uploads.plain_folder("sanguity-apple-health-") as tmp:   # the plaintext copy lives only this long (#1537)
        out = apple_health.parse({"apple_health_export/export.xml": _apple_health_xml(path, tmp)})
    return watch_store.save_import(db, pid, out["data"]["watch"]), out["warnings"]


def _user(db, name):
    return accounts.named(db, name) or sys.exit(f"No account named {name!r}.")


ACCESS_WORDS = ("accounts, passwords, passkeys, two-factor sign-in, linked sign-in identities, who may see each profile, share links, "
                "calendar feeds, "
                "phone upload secrets and connected sources' sign-ins")


# (#964) said whatever any profile does, so the words never tell an admin which profiles track their cycle
CYCLE_KEPT = ("Each profile's cycle tracking was kept as it is today, on or off, not the backup's: where it's off now, or "
              "its cycle records were deleted after the backup was made, the cycle records the backup holds weren't "
              "brought back, and the watch receiver deletes its copy of them when it starts.")
CYCLE_THEN = "Each profile's cycle tracking is the backup's too, on or off as it was then."
OFFSITE_PHRASE_THEN = ("The recovery phrase for off-site copies wasn't brought back with the backup: it may be older than "
                       "the one the copies' key envelope is under now. Make a new one under Settings → Install → Backups → "
                       "Off-site copies once Sanguity is running.")   # (#156) disaster recovery (backup._ready)
# (#1005) every install setting: General's, the sync defaults, the backup schedule and how many it keeps
SETTINGS_KEPT = ("The server's own settings were kept as they are today, not the backup's: those on Settings → Install → General, "
                 "the sync defaults, and the backup schedule and how many backups it keeps, and Off-site copies (where they "
                 "go, the storage's sign-in and the recovery phrase); and those that need a restart "
                 "(server-settings.json) and built-in HTTPS's certificate and key.")


def create_user(db, username, admin=False):
    """create-user's account (tools/app_test_accounts.py makes its accounts with it too): a one-time password, and with
    admin, the install's first account takes the profiles nobody has access to. Logged as the command line's. Returns
    (user id, one-time password, the profiles it took); exits saying why when it can't be made."""
    name, claimed = sec.username_typed(username), []
    temp = accounts.temp_password()
    temp_hash = sec.hash_password(temp)   # (the slow hash before the write lock: the app's writers don't wait on it)
    # (#1575) one transaction: the account, whether it's the install's first (as first-run setup checks, inside its
    # own) and what it takes, so a setup or another create-user at the same moment can't make both "first"
    with dbm.transaction(db):
        try:
            uid, pw = accounts.create(db, username, is_admin=admin, temp=temp, pw_hash=temp_hash)
        except accounts.AccountError as e:
            sys.exit(str(e))
        activity.log(db, "account.create", detail={"username": name, **({"admin": True} if admin else {})},
                     actor=activity.COMMAND_LINE)
        if admin:   # an admin created here also finishes first-time setup
            if db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1:
                # only the install's first account takes the profiles nobody has access to (the records already
                # here), as first-run setup's does: a later admin gets no records by being one
                claimed = accounts.claim_unowned(db, uid)
                for pid in claimed:
                    activity.log(db, "share", profile_id=pid, detail={"username": name, "role": "owner", "claimed": True},
                                 actor=activity.COMMAND_LINE)
            else:
                accounts.forget_setup_code(db)
    return uid, pw, claimed


def share(db, pid, u, role):
    """share's access: the account u (its users row) is given role on profile pid, or has it changed, as the app's
    Sharing does; logged when it changed. Returns the role it had (None). Exits when there's no such profile."""
    from . import whats_new
    if not db.execute("SELECT 1 FROM profiles WHERE id=?", (pid,)).fetchone():
        sys.exit(f"No profile {pid}.")
    old = main.role_of(db, u["id"], pid)
    accounts.end_lost_access(db)   # as the app's Sharing does (#590): what ended with lost access stays ended
    db.execute("""INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)
                  ON CONFLICT(user_id, profile_id) DO UPDATE SET role=excluded.role""", (u["id"], pid, role))
    whats_new.start(db, u["id"], pid)   # (#1670) nothing already there is new to them; a role changed keeps theirs
    accounts.end_lost_access(db)
    if old != role:
        activity.log(db, "share", profile_id=pid, detail={"username": u["username"], "role": role, **({"from": old} if old else {})},
                     actor=activity.COMMAND_LINE)
    return old


def create_profile(db, name, u):
    """create-profile's profile: a new, empty one named name, owned by u (its users row), logged. Returns its id."""
    pid = prof.create_profile(db, bidi.strip(name).strip()[:80] or "Profile", owner_id=u["id"])   # (#1818) shown as typed
    activity.log(db, "create", profile_id=pid, actor=activity.COMMAND_LINE)
    return pid


def _say_server_files(got):
    """(#1177) What a disaster recovery did with the backup's server files (backup._put_server_files), in words."""
    if got.get("restored"):
        print("Put back from the backup: " + ", ".join(got["restored"]) + ".")
    if got.get("kept"):
        print("Kept as they are here, not the backup's: " + ", ".join(got["kept"]) + ".")
    if got.get("failed"):
        print("Couldn't be written here, so they aren't back: " + ", ".join(got["failed"]) + ". Restore them by hand.")
    if got.get("unread"):
        print("Couldn't be put back, as it can't be read: " + ", ".join(got["unread"]) + ".")


def _say_reencrypted(left):
    """(#1189) What reencrypt says of the older keys: the watch receiver's files are re-encrypted only by the receiver
    as it starts, so an older key can't go while any of them (left: atrest.receiver_on_older_keys) still needs it."""
    then = (" Backups made before, and what a restore set aside (before-restore-<time>/ folders, the receiver's too), "
            "still need the older keys: keep a copy of them as long as you keep those.")
    restart = ("restart the receiver (docker compose restart receiver) with every line still in the key file: it "
               "re-encrypts its files as it starts. Remove an older line only once its log shows it has started.")
    if left:
        return (f"Keep the older keys for now: {left} of the watch receiver's files (its database, uploads and summaries) "
                f"are still encrypted with one, and it can't start without it. To re-encrypt them, {restart}" + then)
    if left is None:
        return ("The watch receiver's files can't be seen from here (SANGUITY_WATCH_STORE isn't set), so whether they "
                f"still need an older key can't be told. If you run the receiver, first {restart} Then older keys can be "
                "removed from the key file." + then)
    return "Older keys can now be removed from the key file." + then


def _say_access(a, created, aside):
    """What a restore did with who may get in (#917, backup._ready), in words."""
    ended = a.get("sessions", 0)
    out = f"Everyone is signed out ({ended} sign-in{'s' if ended != 1 else ''} ended)."
    if a.get("kept"):
        print(f"Today's {ACCESS_WORDS} were kept as they were before the restore; only the records are the backup's. " + out)
        print(CYCLE_KEPT)
        print(SETTINGS_KEPT)
    else:
        why = {"none": "There was no database here to keep them from",
               "unreadable": "The database it replaced can't be read (it's damaged; it's kept with what was replaced), so "
                             "they weren't kept from it"}.get(a.get("why"),
               "The database it replaced isn't this install's (another's, or one this key can't read), so they weren't "
               "kept from it")
        print(f"{why}: the {ACCESS_WORDS} are the backup's, as they were on {created}. A share link revoked, a member "
              "removed, an account removed or disabled, or a password or passkey changed since then is as it was then: "
              f"check Settings → Install → Accounts and sign-in, and Profile → Sharing → People for each profile, before you "
              f"share the address again. {out}")
        print(CYCLE_THEN)
        named = a.get("settings") or []
        print("The server's own settings are the backup's too, as they were then: " + (
            ", ".join(named) + "." if named else "it had none saved, so each is its default (or the environment's)."))
        if a.get("offsite_phrase"):
            print(OFFSITE_PHRASE_THEN)
    for pid, name in a.get("back") or ():
        print(f"Profile {pid} ({name}) was deleted after the backup was made and is back, with nobody given access to it: "
              "an admin gives it an owner under Settings → Install → Accounts and sign-in (Profiles without an owner), or with "
              f"python -m server.manage share {pid} USERNAME owner.")
    for pid, name in a.get("gone") or ():
        print(f"Profile {pid} ({name}) was made after the backup and isn't in it: its records are in {aside}.")
    for pid, then, now in a.get("other") or ():   # (#1189) the same number, another profile
        print(f"Profile {pid} in the backup ({then}) isn't today's profile {pid} ({now}): it is another profile with the "
              f"same number (made on another copy of this install, or a number given again by an older version). "
              f"{now}'s members, share links, calendar feeds, notifications, phone upload secret, cycle tracking and "
              f"connected sources weren't given to {then}, and {now}'s records are in {aside}. {then} is back with "
              "nobody given access to it: an admin gives it an owner under Settings → Install → Accounts and sign-in "
              f"(Profiles without an owner), or with python -m server.manage share {pid} USERNAME owner.")


WHERE = {"environment": "set by the container", "install": "saved in the app", "file": "changed on the page, applied at start",
         "default": "the default"}


def _shown(v):
    if isinstance(v, bool):
        return "on" if v else "off"
    if isinstance(v, (list, tuple)):
        return ", ".join(map(str, v)) or "(none)"
    return "(none)" if v in ("", None) else str(v)


def _config(db, args):
    """config show, config reset SETTING|--all (#1006): the way back in when a value saved in the app locks people out.
    (#156) A setting of a page of its own (settings.OWN_PAGES: Off-site copies) is shown, but never reset here: reset
    NAME refuses, saying where it's changed, and --all leaves it and says so."""
    have, unread = settings.stored(db, "install"), settings.unread_rows(db)   # (#1735) unread: shown by what it stands for
    defs = [d for d in settings.SETTINGS.values() if d.scope == "install"]
    if args[:1] == ["show"]:
        rows, nxt = [], server_settings.next_values()   # (#1121) the file's: as the last start that worked had them

        def after(name, src):
            d = server_settings.DEFS.get(name)
            if d is None or src in ("environment", "install") or nxt.get(name, d.default) == server_settings.lookup(name)[1]:
                return ""
            return f"  (after a restart: {_shown(nxt.get(name, d.default))})"
        for name in config.VARS:
            src, value = config.lookup(name)
            d = settings.SETTINGS.get(config.VARS[name].setting or "")
            note = f"  (saved in the app: {_shown(have[d.key])}, not in force)" if d and d.key in have and src != "install" else ""
            rows.append((name + (f" ({d.key})" if d else ""), _shown(value), WHERE[src] + note + after(name, src)))
        for name in server_settings.DEFS:
            if name not in config.VARS:
                src, value = server_settings.lookup(name)
                rows.append((name, _shown(value), WHERE[src] + after(name, src)))
        for d in defs:
            if not d.env:
                rows.append((d.key, _shown(have.get(d.key, d.default)) if not d.private else "(private)",
                             WHERE["install" if d.key in have else "default"]))
        wide = max(len(r[0]) for r in rows)
        for name, value, src in rows:
            print(f"{name:<{wide}}  {value[:60]:<20}  {src}")
        if config.saved_ignored():
            print("SANGUITY_SAVED_SETTINGS=off: the values saved in the app are left out while it's set.")
        st = server_settings.state()
        if st["unreadable"]:
            print(st["unreadable"])
        if st["fell_back"]:
            print(f"The last start fell back to the settings before: {st['fell_back']['why']}")
        return
    if args[:1] == ["set"] and len(args) == 3:
        return _config_set(db, args[1].strip(), args[2])
    if args[:1] != ["reset"] or len(args) != 2:
        sys.exit(__doc__)
    restart, replaced = [], False
    left = []   # (#156) the pages whose own settings --all leaves, where one has a value saved
    if args[1] == "--all":
        chosen = [d for d in defs if not settings.elsewhere(d)]
        left = sorted({settings.OWN_PAGES[d.section] for d in defs if settings.elsewhere(d) and (d.key in have or d.key in unread)})
        replaced = bool(server_settings.read_doc()[1])   # (#1741) a file that can't be read is replaced below
        restart = server_settings.reset()
        if replaced:
            print(f"The settings file ({server_settings.path()}) couldn't be read, so it was replaced with the defaults.")
    elif args[1].strip() in server_settings.DEFS and not getattr(config.VARS.get(args[1].strip()), "setting", None):
        # (#1121) one that needs a restart: the file's value, good and pending
        name = args[1].strip()
        try:
            restart = server_settings.reset([name])
        except server_settings.Refused as e:   # (#1713) a settings file that can't be read
            sys.exit(str(e).replace("Not saved", "Not reset", 1))
        if not restart:
            print(f"{name} has no value changed on the page (it's {WHERE[server_settings.lookup(name)[0]]}): nothing to reset.")
        chosen = []
    else:
        name = args[1].strip()
        d = settings.SETTINGS.get((config.VARS[name].setting if name in config.VARS else name) or "")
        if d is None or d.scope != "install":
            if name in config.VARS:
                print(f"{name} has no value saved in the app (it's {WHERE[config.source(name)]}, and it can only be "
                      "changed where the server is set up): nothing to reset.")
                return
            sys.exit(f"There's no server setting called {name!r}. python -m server.manage config show lists them.")
        if (no := settings.elsewhere(d)):   # (#156) a page's own
            sys.exit(no)
        chosen = [d]
    gone = []
    with dbm.transaction(db):
        for d in chosen:
            if settings.clear(db, [d.key], "install"):
                activity.log(db, "settings.install", detail={"setting": d.key, "label": d.label, "reset": True,
                             **({} if d.private else {"from": None if d.key in unread else have.get(d.key), "to": d.default})}, actor=activity.COMMAND_LINE)
                gone.append(d)
        for name in restart:
            d = server_settings.DEFS[name]
            activity.log(db, "settings.install", detail={"setting": name, "label": f"{d.label} ({d.group}), at the next restart",
                         "reset": True, "from": restart[name], "to": d.default}, actor=activity.COMMAND_LINE)
    for name in restart:
        src, value = server_settings.lookup(name)
        print(f"{name}: back to {_shown(server_settings.DEFS[name].default)}"
              + " once the app starts again (docker compose restart app, or restart it where it's deployed).")
    if not gone and chosen and not restart and not replaced and not left:
        print("Nothing to reset: " + ("no setting has a value saved in the app." if args[1] == "--all"
                                      else f"{chosen[0].key} has no value saved in the app."))
    for d in gone:
        src, value = config.lookup(d.env) if d.env else ("default", d.default)
        was = ("private" if d.private else "one that couldn't be read back" if d.key in unread or d.key not in have
               else _shown(have[d.key]))   # (#1735) never the strictest value standing in for it
        print(f"{d.env or d.key}: the value saved in the app ({was}) is gone; "
              f"it's {_shown(value)} now, {WHERE[src]}.")
    for where in left:
        print(f"The settings under {where} were left as they are: they're changed only there.")
    if gone:
        print("The running app uses it within a few seconds; nothing needs restarting.")


def _config_set(db, name, text):
    """(#1158) config set NAME VALUE: the page's own checks, then saved and logged by the command line. A variable's name
    or an install setting's key; one that needs a restart is saved for the next start (as the page saves one, #1121)."""
    if name in config.CONTAINER and name != "TMPDIR":   # (that one is the phone app's alone)
        sys.exit(f"{name} is the container's own, not a setting: {config.CONTAINER[name]}.")
    d = settings.SETTINGS.get((config.VARS[name].setting if name in config.VARS else name) or "")
    if d is not None and (no := settings.elsewhere(d)):   # (#156) a page's own: before its value is checked
        sys.exit(no)
    if d is not None and d.scope == "install":
        try:
            if d.env:
                raw = config.VARS[d.env].read(text.strip())
            else:   # a number, a list or true/false as JSON; else the text itself
                try:
                    raw = json.loads(text)
                except ValueError:
                    raw = text
            value = d.clean(list(raw) if isinstance(raw, tuple) else raw)
        except (ValueError, TypeError) as e:
            # (Python's own words for a number that isn't one)
            sys.exit(f"Not saved: {text!r} isn't a whole number." if str(e).startswith("invalid literal for int") else f"Not saved: {e}")
        old = settings.stored(db, "install").get(d.key, d.default)
        with dbm.transaction(db):
            settings.put(db, d.key, value)
            activity.log(db, "settings.install", detail={"setting": d.key, "label": d.label,
                         **({} if d.private else {"from": old, "to": value})}, actor=activity.COMMAND_LINE)
        print(f"{d.env or d.key}: {_shown(value)}, saved in the app. The running app uses it within a few seconds.")
        return
    if name in server_settings.DEFS:
        dd = server_settings.DEFS[name]
        try:
            changed = server_settings.change({name: text.strip()}, by="the command line")
        except server_settings.Refused as e:
            sys.exit(f"Not saved: {e}")
        with dbm.transaction(db):
            for n, old, new in changed:
                activity.log(db, "settings.install", detail={"setting": n, "label": f"{dd.label} ({dd.group}), at the next restart",
                             "from": old, "to": new}, actor=activity.COMMAND_LINE)
        print(f"{name}: {_shown(server_settings.next_values().get(name, dd.default))} once the app starts again (docker "
              "compose restart app, or restart it where it's deployed)." if changed else f"{name} has that value already.")
        return
    sys.exit(f"There's no server setting called {name!r}. python -m server.manage config show lists them.")


OFFSITE_POLL = 2   # seconds between looks at a run the app's off-site thread was asked for
OFFSITE_KINDS = {"send": "upload", "list": "list", "check": "check", "fetch": "fetch"}


def _size_words(n):
    return f"{n / 2**30:.1f} GB" if n >= 2**30 else f"{n / 2**20:.1f} MB" if n >= 2**20 else f"{max(1, round(n / 1024))} KB"


def _at(t):
    try:
        return datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError, OverflowError, OSError):   # (a time kept that isn't on the calendar)
        return "a date far ahead"


def _offsite_status(st):
    """offsite status: offsite_jobs.status() in lines; never the sign-in, and nothing the storage said."""
    if st["state"] == "off":
        print("Off-site copies: off.")
        return
    if "target" in st:
        t = st["target"]
        if st.get("kind") == "webdav":
            print(f"Off-site copies: WebDAV at {t['host']}, folder {t.get('path') or t['prefix'] or '/'}.")
        else:
            print(f"Off-site copies: S3-compatible storage at {t['host']}, bucket {t['bucket']}, folder {t['prefix'] or '/'}.")
        print(f"Sending: {settings.OFFSITE_SEND[st['send']]}; checks: {settings.OFFSITE_CHECKS[st['check']]}; old copies "
              f"deleted by: {settings.OFFSITE_DELETES[st['deletes']]}.")
        n = st["newest"]
        print(f"Copies there: {st['copies']}, the newest {n['name']} (sent {_at(n['uploaded'])})." if n else "No copies there yet.")
        if st["runs"]:
            r = st["runs"][0]
            print(f"Last run: {r['kind']} {r['state']}, {_at(r['finished'] or r['started'] or r['created'])}"
                  + (f": {r['message']}" if r["message"] else "."))
    for w in st["warnings"]:
        print(f"Warning: {w}")


def _offsite_run(db, offsite_jobs, what, name):
    """offsite send|list|check NAME|fetch NAME: asked of the app's off-site thread while the app runs (waiting for it,
    as long as this is let), else run here; the run's message, and exit 1, when it fails."""
    kind = OFFSITE_KINDS[what]
    try:
        if offsite_jobs.config(db) is None:
            raise offsite_jobs.Refused(offsite_jobs.Refused.OFF)
        rid = offsite_jobs.submit(db, kind, name=name, actor=activity.COMMAND_LINE)
    except (offsite_jobs.Refused, offsite_jobs.Busy) as e:
        sys.exit(str(e))
    name = db.execute("SELECT file FROM offsite_runs WHERE id=?", (rid,)).fetchone()[0]
    if backup._app_is_running():
        print("Asked the app to " + {"upload": "send the newest backup", "list": "list the copies", "check": f"check {name}",
                                     "fetch": f"bring {name} back"}[kind] + "; it starts within a minute.", flush=True)
        stage = None
        try:
            while True:
                r = db.execute("SELECT state, stage, done, total FROM offsite_runs WHERE id=?", (rid,)).fetchone()
                if r is None or r["state"] in ("done", "failed"):
                    break
                if r["stage"] and r["stage"] != stage:
                    stage = r["stage"]
                    print(f"{stage}: {r['done'] or 0} of {r['total'] or 0}", flush=True)
                time.sleep(OFFSITE_POLL)
        except KeyboardInterrupt:
            print("Stopped waiting. It carries on in the app: python -m server.manage offsite status says how it goes.")
            return
    else:
        offsite_jobs.run(rid)
    r = db.execute("SELECT * FROM offsite_runs WHERE id=?", (rid,)).fetchone()
    if r is None:
        sys.exit(offsite_jobs.Refused.WENT_WRONG)
    if r["state"] != "done":
        sys.exit(r["message"] or offsite_jobs.Refused.WENT_WRONG)
    result = json.loads(r["result"]) if r["result"] else {}
    if kind == "upload":
        print(f"Sent {r['file']} ({_size_words(result.get('size') or 0)}).")
        if r["message"]:   # (sent, but not listed afterwards)
            print(r["message"])
    elif kind == "list":
        n = result.get("copies", 0)
        print(f"Listed {n} cop{'y' if n == 1 else 'ies'} at the storage.")
    elif kind == "check":
        if not r["ok"]:
            sys.exit(f"Checked {r['file']}: not good. {r['message']}")
        print(f"Checked {r['file']}: good.")
    elif r["message"] == offsite_jobs.Refused.FETCHED:
        print(f"Brought {r['file']} back. {r['message']}")
    else:
        print(r["message"])


def _made(m):
    return m.get("created") or "an unknown date"


def _reading(e):
    """Whether an OSError of a backup is of a file it reads (its data), not of the folder it writes to."""
    return isinstance(e.filename, str) and any(d and e.filename.startswith(os.path.join(d, "profiles", ""))
                                               for d in (config.DATA_DIR, config.WATCH_STORE))


def _backup_command(cmd, args):
    """backup, verify, check and restore: these work on the files, so no database connection is held open meanwhile."""
    try:
        if cmd == "backup":
            try:
                keep = int(args[args.index("--keep") + 1]) if "--keep" in args else None
            except (ValueError, IndexError):
                sys.exit("--keep takes a whole number: how many of the newest backups to keep.")
            dest = next((a for a in args if not a.startswith("--") and a != str(keep)), None)
            try:
                path = backup.create(dest, keep)
            except OSError as e:
                sys.exit(f"Couldn't make the backup in {dest or config.BACKUP_DIR} ({e.strerror or e}). Give a folder this user "
                         "can write, with room for it." if not _reading(e) else f"Couldn't make the backup: {e.filename} couldn't "
                         f"be read ({e.strerror}).")
            print(f"Backup written: {path}")
            if backup.verify(path).get("counts", 0) is None:   # (#959)
                print(f"It was written without its row counts and its seal: the encryption key at {config.KEY_FILE} couldn't "
                      "be read, and they're sealed with it. Its files are all in it as they are, but Check a backup will say "
                      "it isn't good, and a restore asks first. Put the key file in place (or set SANGUITY_KEY_FILE) and "
                      "make another backup.")
        elif cmd == "verify" and args:
            m = backup.verify(args[0])
            print(f"OK: backup from {_made(m)}, {len(m['files'])} files, database schema {m['schema']}.")
        elif cmd == "check" and args:
            got = backup.check(args[0])
            if not got["ok"]:
                sys.exit("Not good: " + " ".join(got["problems"]))
            w = got.get("watch")   # the receiver's data (#227)
            print(f"Good: the backup from {_made(got)} restored into a temporary folder, {got['files']} files and "
                  f"{sum(c['backup'] for c in got['counts'].values())} database rows as it had when it was made"
                  + (f", and the phone and watch data of {w['profiles']} profile{'s' if w['profiles'] != 1 else ''} "
                     f"({w['counts']['readings']['backup']} readings, {w['counts']['uploads']['backup']} archived uploads)"
                     if w else ", without phone and watch data") + ". The copy was deleted.")
            for note in got.get("notes") or ():
                print(note)
            if found := got.get("unloaded"):
                print(backup.unloaded_words(found))
        elif cmd == "restore" and args:
            if "--put-back" in args and set(args) <= {"--put-back", "--yes"}:
                return _put_back("--yes" in args)
            archive = next((a for a in args if not a.startswith("--")), None)
            if archive is None or {a for a in args if a.startswith("--")} - {"--yes", "--rollback", "--unsealed"}:
                sys.exit(__doc__)
            rollback = "--rollback" in args   # (#1598) the updater's runner, when the new version didn't start
            m = backup.verify(archive)
            unsealed = not backup.seal_state(m)   # (a backup changed since it was made: refused, in words)
            if unsealed and rollback:   # the update's own backup was made by a version that seals: one without is not it
                sys.exit(backup.unsealed_words(m) + " Going back from an update takes only a sealed backup. Nothing changed. "
                         "If you made this one yourself and kept it safe, restore it by hand instead (restore NAME, "
                         "without --rollback).")
            elif unsealed:
                print(backup.unsealed_words(m))
                if "--unsealed" not in args and (not sys.stdin.isatty() or input(
                        "Restore it only if you made it yourself and kept it safe. Type yes to go on: ").strip().lower() != "yes"):
                    sys.exit("Nothing changed. (Add --unsealed to restore a backup without a seal without being asked.)")
            if (state := backup.unfinished()) is not None:
                print("An earlier restore here was stopped before it finished. What was here before it is put back first; then "
                      "this restore begins." if state else backup.unfinished_words(state))
            if rollback:
                print(f"Backup from {_made(m)}: {len(m['files'])} files. Going back from an update (--rollback) puts "
                      "all of this backup's data in place as it was when it was made, as disaster recovery does: today's "
                      f"data, from the newer version, is moved aside and deleted {backup.KEEP_DAYS} days later. Everyone "
                      "is signed out.")
                if (ended := backup.stuck_run(os.path.basename(archive))) is not None:
                    when = f" on {time.strftime('%Y-%m-%d %H:%M', time.localtime(ended))}" if ended else ""
                    print(f"This update ended as stuck{when}. Accounts and access changed since then are undone: they go "
                          "back to how the backup has them.")
            elif backup.todays_database() and backup.todays_unreadable(archive, m):
                print(f"Backup from {_made(m)}: {len(m['files'])} files. The database here can't be read (damaged, locked, or not "
                      f"this user's to read), so today's accounts and access can't be kept from it: after the restore the {ACCESS_WORDS}, cycle tracking and server "
                      "settings are the backup's, as they were when it was made. A share link revoked, a member removed, an "
                      "account removed or disabled, or a password or passkey changed since then is as it was then. Everyone "
                      "is signed out.")
            elif backup.todays_database():
                print(f"Backup from {_made(m)}: {len(m['files'])} files. Restoring replaces this install's profiles and "
                      f"records with the backup's (the current ones are moved aside, and deleted {backup.KEEP_DAYS} days "
                      f"later), keeping today's {ACCESS_WORDS}, and each profile's cycle tracking as it is today. Everyone is "
                      "signed out.")
            else:   # (#1104) disaster recovery: no database to keep any of it from
                print(f"Backup from {_made(m)}: {len(m['files'])} files. There's no database in {config.DATA_DIR}, so "
                      f"restoring puts all of the backup's in place: its profiles and records, and its {ACCESS_WORDS}, "
                      "cycle tracking and server settings, as they were when it was made.")
            if "--yes" not in args and (not sys.stdin.isatty() or input("Type yes to restore: ").strip().lower() != "yes"):
                sys.exit("Nothing changed. (Add --yes to restore without being asked.)")
            m, aside = backup.restore(archive, rollback=rollback, unsealed=unsealed)
            if rollback:
                where = (f"Today's data is in {aside}: the app deletes it {backup.KEEP_DAYS} days from now "
                         "(RESTORE_KEEP_DAYS), or sooner with Delete now under Settings → Install → Backups." if aside else
                         "There was no data here to replace, so nothing was moved aside.")
                print(f"Restored, going back from the update. {where} Everyone was signed out: the accounts, access and "
                      "settings are as they were just before the update. "
                      f"{(m.get('access') or {}).get('carried', 0)} activity entries made since were kept. Start the app "
                      "again.")
            elif aside:
                print(f"Restored. The data it replaced is in {aside}: the app deletes it {backup.KEEP_DAYS} days from now "
                      "(RESTORE_KEEP_DAYS), or sooner with Delete now under Settings → Install → Backups. It may hold profiles deleted "
                      "since the backup was made. Start the app again.")
            else:   # (#1104) nothing was here to replace
                print("Restored. There was no data here to replace, so nothing was moved aside. Start the app again.")
            if not rollback:   # (#1598) a rollback keeps none of today's access: said above
                _say_access(m.get("access") or {}, m.get("created"), aside)
            if found := (m.get("access") or {}).get("unloaded"):
                print(backup.unloaded_words(found))
            for pid, name in (m.get("access") or {}).get("watch_removed") or ():
                print(f"Profile {pid} ({name}): the backup had it read phone and watch data from a place that isn't its own "
                      "or the receiver's, so that was left out.")
            if m.get("server"):
                _say_server_files(m["server"])
            w = m.get("watch_restored")   # the receiver's data (#227)
            a = m.get("watch_aside")   # (#1189) none in the backup, but today's profile N's is another's
            if a:
                which = ", ".join(f"profile {s}" if s else "the first profile" for s in a["slots"])
                kept = (f"This backup has no phone and watch data ({backup.no_watch_words(m.get('no_watch'))}): the watch "
                        f"receiver's data was left as it is, but for what it keeps for today's {which}, another profile "
                        "than the backup's with the same number, which the backup's would read once it has a phone set up.")
                if a["staged"]:
                    print(kept + " Restart the receiver too (docker compose restart receiver; the all-in-one container: "
                          "restart it): when it starts it moves that to before-restore-<time>/ in its folder.")
                else:
                    print(kept + f" The receiver's keys folder ({os.path.dirname(config.WATCH_KEYS)}) can't be written "
                          "here, so it can't be asked to set that aside: with the receiver stopped, move WATCH_DIR/profiles/N "
                          "and WATCH_DIR/public/profiles/N aside for each (for the first profile: WATCH_DIR's watch.db and "
                          "raw/, and public/daily.json, public/ecg/ and public/cycle.json), then start the receiver.")
            elif w and w["staged"]:
                print(f"The phone and watch data is waiting for the watch receiver in {w['folder']}. Restart the receiver "
                      "too (docker compose restart receiver; the all-in-one container: restart it): when it starts it "
                      "puts the data back, and moves what it has now to before-restore-<time>/ in its folder.")
            elif w:
                print(f"The phone and watch data is in {w['folder']}: the receiver's keys folder ({os.path.dirname(config.WATCH_KEYS)}) "
                      "can't be written here. With the receiver stopped, move its watch.db, raw/ and profiles/ aside in "
                      "WATCH_DIR, move the ones from that folder in, then start the receiver. The app deletes that folder "
                      f"{backup.KEEP_DAYS} days from now, or sooner with Delete now under Settings → Install → Backups, where it's listed: "
                      "it may hold profiles deleted since, and the backup still has it.")
            else:
                print(f"This backup has no phone and watch data ({backup.no_watch_words(m.get('no_watch'))}): the "
                      "watch receiver's data was left as it is.")
        else:
            sys.exit(__doc__)
    except backup.BackupError as e:
        sys.exit(str(e))


def _put_back(yes):
    """restore --put-back: a restore that was stopped part-way undone, after a typed yes."""
    state = backup.unfinished()
    if state is None:
        sys.exit("No restore was stopped part-way here: there's nothing to put back.")
    print(backup.unfinished_words(state))
    if not yes and (not sys.stdin.isatty() or input("Type yes to put back what was here before it: ").strip().lower() != "yes"):
        sys.exit("Nothing changed. (Add --yes to put it back without being asked.)")
    backup.put_back_unfinished()
    print("Put back: the data folder is as it was before that restore. Start the app again.")


def _as_data_owner():
    """(#1538) Run as root (docker exec or docker run on the all-in-one image, which starts as root) with the data folder
    another user's: become that user and group, with no other groups, as the app runs, so what this writes (a restore's
    database, a backup, an import, the WAL files of any command) is the app's to open, not root's alone. With the
    folder root's own, or none yet (a container never started, whose setup hands it to PUID:PGID), it stays root, and
    says so."""
    if os.geteuid() != 0:
        return
    try:
        st = os.stat(config.DATA_DIR)
    except OSError:
        st = None
    if st is None or st.st_uid == 0:
        state = "is root's own" if st else "isn't there yet"
        print(f"Running as root: {config.DATA_DIR} {state}, so what this writes will be root's and the app may not open "
              "it. On the all-in-one container, start the container once first (its setup hands the folder to PUID:PGID), "
              "stop it, then run this again.", file=sys.stderr, flush=True)
        return
    try:
        os.setgroups([])
        os.setgid(st.st_gid)
        os.setuid(st.st_uid)
    except OSError:   # (without the capabilities to switch: compose's services drop them)
        sys.exit(f"Can't run as {st.st_uid}:{st.st_gid}, the owner of {config.DATA_DIR}, from here: run the command as "
                 f"that user (docker exec -u {st.st_uid}:{st.st_gid} ..., or docker compose exec app ...).")
    print(f"Running as {st.st_uid}:{st.st_gid}, the owner of {config.DATA_DIR}, so the app can open what this writes.",
          file=sys.stderr, flush=True)


def _update_end(db, yes):
    """(#1598, review I3) An update that never finished, ended by hand: what it is and what ending it does, a typed yes,
    then updater.end_by_hand. Refused (sys.exit with why) while the updater shows a sign of work on it."""
    from . import updater
    from datetime import datetime
    try:
        got = updater.to_end(db)
    except updater.Refused as e:
        sys.exit(str(e))
    if got is None:
        lifted = updater.frozen() is not None or dbm.meta_get(db, updater.META) is not None
        if lifted:
            updater.thaw(db)
        print("There's no update under way." + (" A freeze no update held was lifted: the app takes changes again (a "
                                                  "running app within seconds)." if lifted else ""))
        return
    r, ahead = got
    when = datetime.fromtimestamp(r["created"]).strftime("%Y-%m-%d %H:%M")
    were = "it was" if len(ahead) == 1 else "they were"
    left_out = f" ({' and '.join(ahead)} gave a time ahead of this server's clock, so {were} left out)" if ahead else ""
    print(f"The update from {r['from_version']} to {r['to_version']}, asked for by {r['created_name']} at {when}, is "
          f"{r['state'].replace('_', ' ')}, and it has shown no sign of life for long enough{left_out}. Ending it "
          "by hand marks it failed, lifts the freeze, tells the updater to stand down and clears the update's files from "
          "its folder. If the update went ahead in part, Sanguity may be half updated: check the version it runs and its "
          "records afterwards.")
    if not yes and (not sys.stdin.isatty() or input("Type yes to end it: ").strip().lower() != "yes"):
        sys.exit("Nothing changed. (Add --yes to end it without being asked.)")
    try:
        got = updater.end_by_hand(db)
    except updater.Refused as e:
        sys.exit(str(e))
    if got is None:
        print("There's no update under way: it ended meanwhile.")
        return
    r, cleared, told = got
    backup = (f"the backup made just before it is {r['backup']} (restore it without --rollback to go back, keeping "
              "today's accounts and access)" if r["backup"] else "no backup was made before it")
    gone = f"Cleared from the updater's folder: {', '.join(cleared)}. " if cleared else ""
    print(f"Ended the update from {r['from_version']} to {r['to_version']} as failed, by hand. The freeze is lifted: the "
          f"app takes changes again (a running app within seconds). {gone}"
          f"{'cancel.json tells the updater to stand down. ' if told else ''}Check the version Sanguity runs "
          f"(Settings → Install → About) and its records; {backup}.")


def run(argv):
    _as_data_owner()   # before anything (#1538)
    atrest.keep_private(walk=False)   # what a command makes is the app's user's alone, as the app's is (#935)
    if not argv or argv[0] not in ("verify", "check", "restore", "version"):
        backup.refuse_unfinished()   # no command on part of the data, nor on a new database in its place
    if argv and argv[0] in ("backup", "verify", "check", "restore"):
        return _backup_command(argv[0], argv[1:])
    if argv and argv[0] == "version":   # (#1405) what the app's menu says, and whether it's ready for 0.5.0; read-only
        from . import general, ready
        print(general.version()["label"], flush=True)
        print(ready.words(ready.on_disk()), file=sys.stderr, flush=True)   # (the output itself stays the version alone)
        return
    if argv and argv[0] == "lab-names":   # read-only: never migrates or writes the database (lab_names.py)
        from . import lab_names
        return lab_names.run(argv[1:])
    dbm.init()
    db = dbm.connect()
    try:
        prof.check_folders(db)   # (#1215) as the app's start: no command on a database that doesn't know profiles/
        _command(db, argv)
    finally:
        db.close()


def _pid(text):
    try:
        return int(text)
    except ValueError:
        sys.exit(f"{text} isn't a profile's number: python -m server.manage list shows them.")


def _has_settings(src):
    """Whether an import's folder or zip has a settings.json, which replaces the profile's settings."""
    if not os.path.isfile(src):
        return os.path.isfile(os.path.join(src, "settings.json"))
    try:
        with zipfile.ZipFile(src) as z:
            return "settings.json" in z.namelist()
    except (OSError, ValueError, zipfile.BadZipFile):   # (the import says it)
        return False


def _ask_import(db, pid, src, yes):
    """Before import replaces a profile's records, or the settings set for it: what it has now, and a typed yes. Nothing
    asked where nothing is replaced."""
    n, docs = (db.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (pid,)).fetchone()[0] for t in ("events", "documents"))
    own = _has_settings(src) and any(
        (s := settings.SETTINGS.get(r["key"])) and s.scope == "profile"
        for r in db.execute("SELECT key FROM settings WHERE profile_id=? AND user_id IS NULL", (pid,)))
    if not (n or docs or own or records.imports(db, pid)):
        return
    name = db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()[0]
    print(f"Profile {pid}, \"{name}\", has {n} record{'s' if n != 1 else ''} and {docs} document{'s' if docs != 1 else ''}"
          f"{', and settings of its own' if own else ''}. "
          "Importing replaces all of them, records typed in or uploaded included, with the import's, and its settings when the "
          "import has some. That can't be undone: make a backup first (python -m server.manage backup), or import into a new "
          "profile (create-profile).")
    if not yes and (not sys.stdin.isatty() or input("Type yes to replace them: ").strip().lower() != "yes"):
        sys.exit("Nothing changed. (Add --yes to import without being asked.)")


def _command(db, argv):
    cmd, args = (argv[0], argv[1:]) if argv else ("", [])
    if cmd not in ("", "list"):   # passwords are hashed with the pepper, which the data key unlocks
        atrest.check_key(db)
        atrest.load_pepper(db)
        # (#1333) the app's one-off fill of the lab name maps from before #1332, as its start does, before this command
        # can store one in today's terms (manage import of an export made now, before the app's first start on this
        # version), which the fill would otherwise change at that start. Once: a no-op where it has run
        if (kept := settings.keep_record_names(db)):
            print(settings.kept_record_names_said(kept), file=sys.stderr, flush=True)
        # (#1401) the Key documents' marks moved into the catalogue, as the app's start does, before this command reads or
        # stores one (a manage import of an export from before DOC-2 moves its own as it's stored: settings.put)
        if (moved := doccat.move_keydocs(db)):
            print(f"Moved the key document marks of the profiles into the documents' catalogue ({moved}).", file=sys.stderr, flush=True)
    if cmd == "list":
        for u in db.execute("SELECT * FROM users ORDER BY username COLLATE NOCASE"):
            flags = [f for f, on in (("admin", u["is_admin"]), ("disabled", u["disabled"]), ("must change password", u["must_change_pw"])) if on]
            print(f"user {u['id']:>3}  {u['username']}" + (f"  ({', '.join(flags)})" if flags else ""))
        for p in db.execute("SELECT * FROM profiles ORDER BY id"):
            who = ", ".join(f"{r['username']}={r['role']}" for r in db.execute(
                "SELECT u.username, m.role FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.profile_id=?", (p["id"],)))
            print(f"profile {p['id']:>3}  {p['name']}" + ("  [setup build]" if p["linked_build"] else "") + f"  {who or 'no members'}")
    elif cmd == "create-user" and args:
        name = args[0].strip()
        uid, pw, claimed = create_user(db, args[0], admin="--admin" in args)
        print(f"Created {name}. One-time password: {pw}  (they choose their own at first sign-in, within {config.setting('TEMP_PASSWORD_DAYS')} days)")
        for pid in claimed:
            pname = db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()[0]
            print(f"{name} is now owner of profile {pid} ({pname}), which nobody had access to: the install's first account takes those.")
        if "--admin" in args and not claimed and (n := db.execute("SELECT COUNT(*) FROM profiles WHERE id NOT IN (SELECT profile_id FROM memberships)").fetchone()[0]):
            print(f"Note: {n} profile{'s' if n != 1 else ''} nobody has access to {'stay' if n != 1 else 'stays'} that way, as an "
                  f"admin gets no records by being one: an admin gives {'each' if n != 1 else 'it'} an owner under Settings → "
                  "Install → Accounts and sign-in (Profiles without an owner), or with python -m server.manage share "
                  "PROFILE_ID USERNAME owner.")
    elif cmd == "reset-password" and args:
        u, enable = _user(db, args[0]), "--enable" in args
        pw = accounts.set_temp_password(db, u["id"])
        if enable:
            accounts.end_lost_access(db)   # what ended while it was disabled stays ended (#590)
            db.execute("UPDATE users SET disabled=0 WHERE id=?", (u["id"],))
        activity.log(db, "account.reset", detail={"username": u["username"]}, actor=activity.COMMAND_LINE)
        if enable and u["disabled"]:
            activity.log(db, "account.enable", detail={"username": u["username"]}, actor=activity.COMMAND_LINE)
        print(f"One-time password for {u['username']}: {pw}  (signed out everywhere; they choose a new one at sign-in, within {config.setting('TEMP_PASSWORD_DAYS')} days)")
        if u["disabled"] and not enable:
            print("Note: this account is disabled, so it still can't sign in. Add --enable to turn it back on.")
        elif u["disabled"]:
            print("The account is enabled again.")
        if oidc.only(db):   # (#1109)
            print("Note: Sign in with OIDC only is on, so passwords don't sign in: it works once `oidc-only off` turns that off.")
    elif cmd == "share" and len(args) == 3 and args[2] in main.RANK:
        pid, u = _pid(args[0]), _user(db, args[1])
        share(db, pid, u, args[2])
        print(f"{u['username']} is now {args[2]} of profile {pid}.")
    elif cmd == "import" and len([a for a in args if a != "--yes"]) == 2 and not any(a.startswith("--") for a in args if a != "--yes"):
        yes, args = "--yes" in args, [a for a in args if a != "--yes"]
        pid = _pid(args[0])
        if not db.execute("SELECT 1 FROM profiles WHERE id=?", (pid,)).fetchone():
            sys.exit(f"No profile {pid}.")
        if not os.path.exists(args[1]):
            raise FileNotFoundError(errno.ENOENT, NOT_HERE, args[1])   # (main says it)
        _ask_import(db, pid, args[1], yes)
        linked = db.execute("SELECT linked_build FROM profiles WHERE id=?", (pid,)).fetchone()[0]
        db.execute("UPDATE profiles SET linked_build=0 WHERE id=?", (pid,))   # it now holds its own data...
        try:
            n = (export.import_archive if os.path.isfile(args[1]) else prof.import_dataset)(db, pid, args[1])
        except export.PartlyImported as e:   # (#1056) its records replaced the profile's: it holds its own data now
            activity.log(db, "import", profile_id=pid, detail={"documents": e.documents}, actor=activity.COMMAND_LINE)
            notify.imported(db, pid, records.imports(db, pid)[-1])   # (#1670, whats-new 4) its records arrived: new records, if wanted
            sys.exit(f"Imported {args[1]} into profile {pid} only in part: {e}, nor those after it. The profile holds "
                     "the zip's records now (it's no longer the setup build's).")
        except BaseException as e:   # ...unless the import failed: then it stays as it was
            db.execute("UPDATE profiles SET linked_build=? WHERE id=?", (linked, pid))
            if isinstance(e, (ValueError, zipfile.BadZipFile)):
                sys.exit(f"Couldn't import {args[1]}: {str(e).rstrip('.')}. Nothing was changed.")
            raise
        activity.log(db, "import", profile_id=pid, detail={"documents": n}, actor=activity.COMMAND_LINE)
        notify.imported(db, pid, records.imports(db, pid)[-1])   # (#1670, whats-new 4) its records arrived: new records, if wanted
        print(f"Imported {args[1]} into profile {pid} ({n} documents).")
    elif cmd == "import-apple-health" and len(args) == 2:
        pid = _pid(args[0])
        if not db.execute("SELECT 1 FROM profiles WHERE id=?", (pid,)).fetchone():
            sys.exit(f"No profile {pid}.")
        if not os.path.isfile(args[1]):
            sys.exit(f"No file {args[1]}.")
        try:
            stored, warnings = import_apple_health(db, pid, args[1])
        except (ValueError, zipfile.BadZipFile) as e:
            sys.exit(f"Couldn't import {args[1]}: {e}")
        activity.log(db, "import", profile_id=pid, actor=activity.COMMAND_LINE,
                     detail={"documents": 0, "source": "apple-health", "days": stored["days"], "workouts": stored["workouts"]})
        for w in warnings:
            print("Note:", w)
        print(f"Imported Apple Health into profile {pid}: {stored['days']} days, {stored['workouts']} workouts.")
    elif cmd == "remove-user" and args:
        u = _user(db, args[0])
        hand = _user(db, args[args.index("--hand-to") + 1]) if "--hand-to" in args else None
        sole = [name for _, name in accounts.sole_owned(db, u["id"])]
        if sole and not hand and "--force" not in args:
            sys.exit(f"{u['username']} is the only owner of {', '.join(sole)}. Add --hand-to USERNAME, or --force to leave "
                     "them without an owner.")
        if u["is_admin"] and db.execute("SELECT COUNT(*) FROM users WHERE is_admin=1 AND disabled=0 AND id<>?", (u["id"],)).fetchone()[0] == 0:
            sys.exit("That's the last active admin.")
        gone = accounts.remove(db, u["id"], hand["id"] if hand else None)
        activity.log(db, "account.remove", detail=gone, actor=activity.COMMAND_LINE)
        print(f"Removed {gone['username']}." + (f" {hand['username']} now owns {', '.join(gone['handed_over'])}." if gone["handed_over"] else ""))
    elif cmd == "disable-2fa" and args:
        u = _user(db, args[0])
        accounts.turn_off_2fa(db, u["id"], passkeys_too=True)
        activity.log(db, "2fa.reset", detail={"username": u["username"]}, actor=activity.COMMAND_LINE)
        print(f"Two-factor sign-in (authenticator app and passkeys) is off for {u['username']}; they're signed out everywhere."
              + (" Their password was only allowed with it, so they'll choose a new one at sign-in." if u["pw_short"] else ""))
    elif cmd == "create-profile" and len(args) == 2:
        u = _user(db, args[1])
        pid = create_profile(db, args[0], u)
        print(f"Created profile {pid}, \"{bidi.strip(args[0]).strip()[:80]}\", owned by {u['username']}.")
    elif cmd == "link-build" and args:
        pid = _pid(args[0])
        if not db.execute("SELECT 1 FROM profiles WHERE id=?", (pid,)).fetchone():
            sys.exit(f"No profile {pid}.")
        failed = prof.link_build(db, pid)
        if failed:
            sys.exit(f"Linked, but the build couldn't be loaded: {failed[pid]}")
        print(f"Profile {pid} now shows the setup build, and follows every rebuild.")
    elif cmd == "reencrypt":
        if backup._app_is_running():   # it would go on writing with the key it loaded, and lose the new one
            sys.exit("The app is running: restart it instead (docker compose restart app), which re-encrypts as it starts.")
        atrest.check_key(db)
        done = atrest.seal_everything(db)
        # (#1189) the receiver's secrets file, written again from the database with the newest key, as the app's start
        # does: read only for a secret whose own row is damaged (it may be sealed with a key the key file no longer has)
        from . import watch_keys
        watch_keys.publish(db)
        print(f"Re-encrypted {done['files']} files and {done['fields']} database fields with the newest key "
              f"({crypto.current_key_id().hex()}).")
        if (n := atrest.repair_state(db)["left"]):
            print(f"{n} couldn't be read, damaged or without the key they were written with, and are left as they were: keep "
                  "every line of the key file while they matter.")
        else:
            print(_say_reencrypted(atrest.receiver_on_older_keys()))
    elif cmd == "config" and args:
        _config(db, args)
    elif cmd == "oidc-only" and args == ["off"]:   # (#1109) the way back in when the sign-in provider keeps everyone out
        cfg = oidc.load(db)
        if "only" in oidc.managed():   # (#1158, opt-in) the environment's: changed there alone
            sys.exit(f"Sign in with OIDC only is managed by the server's environment ({config.managed_by('OIDC_ONLY')}): take it "
                     "out there (or set it to 0) and start the app again.")
        if not cfg["only"]:
            print("Sign in with OIDC only is off already: passwords and passkeys sign in.")
        else:
            oidc.save(db, {**cfg, "only": False})
            activity.log(db, "settings.install", detail={"setting": "oidc.only", "label": "Sign-in provider: sign in with OIDC only",
                                                         "from": True, "to": False}, actor=activity.COMMAND_LINE)
            print("Sign in with OIDC only is off: passwords and passkeys sign in again, in the running app at once.")
    elif cmd == "secrets-rebind" and not args:   # (#1553) the way to point the environment's secrets somewhere new
        from . import outside
        for name, what, was in ((oidc.SECRET_ENV, "sign-in provider set up", oidc.rebind(db)),
                                (outside.PROXY_PASSWORD_ENV, "outbound proxy in force",
                                 outside.rebind_env_password(db))):
            if was is None:
                print(f"{name}: bound to no issuer or proxy yet; nothing to clear.")
                continue
            activity.log(db, "settings.install", detail={"setting": name, "label": f"Where {name} is sent",
                                                         "from": was, "to": f"the {what} at its next use"},
                         actor=activity.COMMAND_LINE)
            print(f"{name}: no longer bound to {was}. It goes to the {what} at its next use, in the running app too.")
    elif cmd == "update" and "--end" in args and set(args) <= {"--end", "--yes"}:   # (#1598) the way out of a stuck update
        _update_end(db, "--yes" in args)
    elif cmd == "demo" and args == ["reset"]:   # (#1176) the nightly reset by hand; never on a normal install
        if not config.DEMO:
            sys.exit(demo.RESET_ONLY_SAID)
        try:
            r = demo.reset(db)
        except demo.DemoError as e:
            sys.exit(str(e))
        print(demo.RESET_DONE_SAID.format(end=r["end"]))
    elif cmd == "offsite" and (args in (["status"], ["send"], ["list"]) or (len(args) == 2 and args[0] in ("check", "fetch"))):
        from . import offsite_jobs   # (#156)
        if args == ["status"]:
            _offsite_status(offsite_jobs.status(db))
        else:
            _offsite_run(db, offsite_jobs, args[0], args[1] if len(args) == 2 else None)
    elif cmd == "sync":
        failed = prof.sync_build(db)
        if failed:
            sys.exit("\n".join(f"Profile {p}: couldn't load the setup build ({why})" for p, why in failed.items()))
        print("Linked profiles are up to date with the setup build.")
    else:
        sys.exit(__doc__)


NOT_HERE = ("no such file or folder here. In Docker the path is the container's: put the file in the backups folder and give "
            "/backups/ and its name.")


def command_line(argv):
    """The command line: run, with what a file or the key file is in the way of said in words."""
    try:
        run(argv)
    except crypto.KeyError_ as e:
        sys.exit(str(e))
    except OSError as e:
        if e.filename is None:   # (nothing of the person's to name: a fault, or a full disk)
            raise
        sys.exit(f"{e.filename}: {e.strerror}" + ("" if e.strerror == NOT_HERE else "."))


if __name__ == "__main__":
    command_line(sys.argv[1:])
