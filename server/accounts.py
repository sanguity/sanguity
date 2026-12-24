"""Creating accounts, shared by the API (setup wizard, admin page) and the command line (server.manage)."""
from contextlib import nullcontext
import os, secrets, sqlite3

from . import calendar, config, db as dbm, security as sec, twofactor


class AccountError(ValueError):
    """field: "username" or "password", the one it's about (setup marks that field, #501)"""
    def __init__(self, message, status=400, field=None):
        super().__init__(message)
        self.status, self.field = status, field


TEMP_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"   # (#1430) lowercase, no look-alikes (l 1, o 0, i): read aloud once


def temp_password_said(typed):
    """(#1430) A one-time password as typed after being read aloud: lowercase, its groups joined by dashes."""
    k = "".join(ch for ch in str(typed) if ch.isalnum()).lower()
    return "-".join(k[i:i + 4] for i in range(0, len(k), 4)) if len(k) == 16 else typed


def temp_password():
    """A one-time password, changed at first sign-in: 4 groups of 4 from 31 characters (79 bits), easy to read aloud."""
    return "-".join("".join(secrets.choice(TEMP_ALPHABET) for _ in range(4)) for _ in range(4))


def create(db, username, is_admin=False, password=None, temp=None, pw_hash=None, uid=None):
    """New account. With no password, it gets a one-time one (returned) that its owner replaces at first sign-in: temp,
    when the caller made it, with pw_hash its hash made before the caller's transaction (the slow hash outside the
    write lock, as set_temp_password's). uid: the id it had, for one whose row was lost (phone.on_start); else the next.
    Returns (user id, one-time password or None)."""
    name = sec.username_typed(username)
    if (p := sec.username_problem(username) or sec.username_problem(name)):   # (as typed too: sign-in reads no more than 64)
        raise AccountError(p, field="username")
    if password is not None and (p := sec.password_problem(password, name)):
        raise AccountError(p, field="password")
    if taken(db, name):
        raise AccountError("That username is taken.", 409, "username")
    temp = None if password is not None else temp if temp is not None else temp_password()
    try:
        uid = db.execute("""INSERT INTO users(id, username, pw_hash, is_admin, must_change_pw, temp_pw_expires, created)
                            VALUES(?, ?, ?, ?, ?, ?, ?)""",
                         (uid, name, pw_hash or sec.hash_password(password if password is not None else temp), int(is_admin),
                          int(temp is not None), temp_expiry() if temp is not None else None, dbm.now())).lastrowid
    except sqlite3.IntegrityError:   # created by someone else since the check above (the UNIQUE index decides)
        raise AccountError("That username is taken.", 409, "username")
    return uid, temp


def taken(db, name):
    """Whether a new account can't be kept as name: one has it, or an older one's, stored with invisible characters, is the
    same without them. The case of ASCII letters doesn't matter, as in the table's own index."""
    same = lambda n: sec.username_typed(n).encode().lower()   # noqa: E731 (bytes: lower() changes A to Z alone)
    return any(same(r["username"]) == same(name) for r in db.execute("SELECT username FROM users"))


def named(db, typed):
    """The account a typed username names, or None: the one of that very name (an older account's may hold invisible
    characters), else the one it's kept as (security.username_typed), so an account answers to its name as it was typed
    when it was made. A disabled one too: the caller says what that means, and never goes on to another."""
    if not sec.valid_utf8(typed):
        return None
    for name in dict.fromkeys((typed.strip(), sec.username_typed(typed))):
        if (u := db.execute("SELECT * FROM users WHERE username=?", (name,)).fetchone()):
            return u
    return None


def temp_expiry():
    return dbm.now() + config.setting("TEMP_PASSWORD_DAYS") * 86400


def set_temp_password(db, uid, pw=None, pw_hash=None):
    """Give an account a new one-time password (an admin's reset): it must be replaced at the next sign-in, stops
    working after TEMP_PASSWORD_DAYS, and every session and known browser of the account ends. Returns it."""
    pw = temp_password() if pw is None else pw
    db.execute("UPDATE users SET pw_hash=?, must_change_pw=1, temp_pw_expires=?, totp_pending=NULL WHERE id=?",
               (sec.hash_password(pw) if pw_hash is None else pw_hash, temp_expiry(), uid))   # (#1435)
    sign_out_everywhere(db, uid)
    return pw


def temp_password_expired(u):
    return bool(u["temp_pw_expires"]) and u["temp_pw_expires"] <= dbm.now()


_on_sign_out = None   # main.py sets it: uid -> drop in-flight sign-in tickets for uid (#1566)


def drop_tickets(db, uid):
    """Drop in-flight second-step sign-in tickets for uid once db commits (#1566)."""
    if _on_sign_out:
        dbm.after_commit(db, lambda uid=uid: _on_sign_out(uid))


def forget_other_devices(db, s, keep_device=None):
    """Forget every known browser of s's account except this browser's (keep_device, or s's device_hash), keeping
    other accounts' rows on a shared browser untouched (#1566). Without a known device for this session, forget all
    known browsers of s's account."""
    keep = keep_device if keep_device is not None else (s["device_hash"] if "device_hash" in s.keys() else None)
    if keep:
        db.execute("DELETE FROM devices WHERE user_id=? AND token_hash<>?", (s["id"], keep))
    else:
        db.execute("DELETE FROM devices WHERE user_id=?", (s["id"],))


def sign_out_everywhere(db, uid, feeds=True):
    """End every session, forget every known browser and drop in-flight sign-in tickets of an account (disabled,
    given a new password, signed in with a recovery code, or its second factors reset). feeds: its calendar feeds
    go too (#590), whose addresses a lost phone's calendar app holds; not when the person turns off their own
    authenticator app. -> whether their notification topic is new (#1558: said where they're there to read it)"""
    from . import notify
    db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    db.execute("DELETE FROM devices WHERE user_id=?", (uid,))
    renewed = notify.renew(db, uid)   # (#1130) their notification topic too, whose address a lost phone's ntfy app holds
    drop_tickets(db, uid)
    if feeds:
        calendar.drop_for(db, uid)
    return renewed


def end_other_sign_ins(db, s, keep_device=None):
    """Every other sign-in of s's account (s, the session in hand): its other sessions, its other known browsers
    (forget_other_devices) and its in-flight sign-in tickets. Alone when a first second factor is turned on (#1568):
    a session made with the password alone doesn't outlast it; nothing was lost, so feeds and topic stay. -> sessions
    ended"""
    n = db.execute("DELETE FROM sessions WHERE user_id=? AND id<>?", (s["id"], s["sid"])).rowcount
    forget_other_devices(db, s, keep_device)
    drop_tickets(db, s["id"])
    return n


def sign_out_others(db, s, keep_device=None):
    """What a lost device leaves (#590, #597, #1194, #1566), ended from the device in hand (s, its session): every
    other sign-in (end_other_sign_ins), the account's calendar feeds, whose addresses that device's calendar app holds,
    and its notification topic, whose address its ntfy app holds. Used by a password change, a passkey's removal and
    Sign out all other devices. -> (sessions ended, feeds ended, whether the topic is new: the person subscribes to it
    again)"""
    from . import notify
    n = end_other_sign_ins(db, s, keep_device)
    return n, calendar.drop_for(db, s["id"]), notify.renew(db, s["id"])


def end_lost_access(db):
    """What depended on access that is gone ends for good (#590), so giving the access back doesn't bring it back:
    share links whose maker is no longer an active owner are revoked (share_links.stop_unowned), calendar feeds whose
    person can no longer view the profile are deleted (calendar.drop_without_access), so are their markers of what
    they've seen on Labs -> Latest (latest_seen.drop_without_access, #1259), and a phone upload secret whose
    maker can no longer change the profile is taken away (watch_keys.end_lost, #929), and notification opt-ins of
    someone no longer a member of the profile, or disabled, are deleted (notify.drop_without_access, #1571), and their
    markers of What's new since the last import (whats_new.drop_without_access, #1670), and their saved Documents
    views of it (docviews.drop_without_access). Call it,
    inside the same transaction, after a change that can take access away and before one that gives it (which also
    catches what an older version left behind)."""
    from . import docviews, latest_seen, notify, share_links, watch_keys, whats_new   # (they import much of the app)
    share_links.stop_unowned(db)
    calendar.drop_without_access(db)
    latest_seen.drop_without_access(db)
    watch_keys.end_lost(db)
    notify.drop_without_access(db)
    whats_new.drop_without_access(db)
    docviews.drop_without_access(db)


def forget_setup_code(db):
    """First-time setup is over: the code no longer works, and its file is gone."""
    dbm.meta_set(db, "setup_code", None)
    try:
        os.remove(config.SETUP_CODE_FILE)
    except FileNotFoundError:
        pass


def new_recovery_codes(db, uid):
    """Replace an account's recovery codes; returns the new ones (shown once, stored only as hashes)."""
    from . import twofactor
    codes = twofactor.new_recovery_codes()
    db.execute("DELETE FROM recovery_codes WHERE user_id=?", (uid,))
    db.executemany("INSERT INTO recovery_codes(user_id, code_hash) VALUES(?, ?)", [(uid, twofactor.recovery_hash(c)) for c in codes])
    return codes


def has_second_factor(db, u):
    """An authenticator app, or a passkey (which checks the person itself)."""
    return bool(u["totp_secret"]) or db.execute("SELECT 1 FROM passkeys WHERE user_id=? LIMIT 1", (u["id"],)).fetchone() is not None


def idp_mfa(s):
    """(#1109) Whether session row s was made by an OIDC sign-in whose provider said more than one factor was used:
    that sign-in counts as one with a second factor (oidc.py), for this session only."""
    return s is not None and "idp_mfa" in s.keys() and bool(s["idp_mfa"])


def signed_in_with_two(db, s):
    """The account has a second factor of its own, or this session's sign-in had the provider's (idp_mfa)."""
    return idp_mfa(s) or has_second_factor(db, s)


def solo_install(db):
    """One account and nobody else on the server."""
    return db.execute("SELECT COUNT(*) FROM users").fetchone()[0] <= 1


def admin_needs_second_factor(db, u):
    """Admin actions need the admin's own second factor (ASVS 4.3.1), except on a one-person install: there the
    admin is the only account, so the rule starts once a second account exists."""
    return bool(u["is_admin"]) and not signed_in_with_two(db, u) and not solo_install(db)


def is_admin(db, s):
    """(#1542) Whether session s has admin access right now: an admin account with a second factor once the server
    has more than one account (matching main.admin)."""
    return s is not None and "is_admin" in s.keys() and bool(s["is_admin"]) and not admin_needs_second_factor(db, s)


def short_password_check(db, uid):
    """After a second factor went: a password only allowed because of it has to be replaced at the next sign-in."""
    u = db.execute("SELECT id, totp_secret FROM users WHERE id=?", (uid,)).fetchone()
    if not has_second_factor(db, u):
        db.execute("UPDATE users SET must_change_pw=1 WHERE id=? AND pw_short=1", (uid,))


def turn_off_2fa(db, uid, passkeys_too=False):
    """The authenticator app off (and with passkeys_too, every passkey: an admin's reset for a lost phone): secret
    and recovery codes gone, its count of wrong codes too (#928), signed out everywhere, and a password that was only
    allowed because of a second factor has to be replaced at the next sign-in. -> whether their notification topic is
    new (sign_out_everywhere)"""
    db.execute("UPDATE users SET totp_secret=NULL, totp_pending=NULL, totp_last_step=0, totp_fails=0 WHERE id=?", (uid,))
    db.execute("DELETE FROM recovery_codes WHERE user_id=?", (uid,))
    if passkeys_too:
        db.execute("DELETE FROM passkeys WHERE user_id=?", (uid,))
    short_password_check(db, uid)
    return sign_out_everywhere(db, uid, feeds=passkeys_too)   # an admin's reset may follow a lost phone; turning one's own off doesn't


# ---------------------------------------------------------------- wrong authenticator codes (#928)

CODES_STOPPED = ("Sign-in with codes from your authenticator app is stopped for this account: "
                 f"{twofactor.STOP_AFTER} wrong codes were entered since its last right one, so someone may know your "
                 "password. Sign in with a recovery code or a passkey, then change your password; or ask an admin to "
                 "reset your two-factor sign-in.")


def codes_stopped(u):
    """Whether account row u's authenticator codes have stopped working (#928)."""
    return bool(u["totp_secret"]) and (u["totp_fails"] or 0) >= twofactor.STOP_AFTER


def code_try(db, uid):
    """An authenticator code about to be checked, counted first, under the write lock (#928): how many tries since the
    last right code, this one included (the one that makes STOP_AFTER is the last); None once STOP_AFTER wrong ones
    have been made, when nothing is checked."""
    with dbm.transaction(db):
        r = db.execute("SELECT totp_fails FROM users WHERE id=?", (uid,)).fetchone()
        if not r or r[0] >= twofactor.STOP_AFTER:
            return None
        db.execute("UPDATE users SET totp_fails=? WHERE id=?", (r[0] + 1, uid))
        return r[0] + 1


def code_right(db, uid, step=None):
    """A right code (its step, so it's never taken again) or a recovery code (step None): the count starts again.
    A code's step is saved only over an earlier one, in the one statement (#1213): the same code sent twice at once
    was checked against the step both read before either saved it; False for the one that came second (used)."""
    if step is None:
        db.execute("UPDATE users SET totp_fails=0 WHERE id=?", (uid,))
        return True
    return bool(db.execute("UPDATE users SET totp_last_step=?, totp_fails=0 WHERE id=? AND totp_last_step<?",
                           (step, uid, step)).rowcount)


def sole_owned(db, uid):
    """Profiles this account is the only active owner of: [(id, name)]. Without it nobody could share or rename them."""
    return [(r["id"], r["name"]) for r in db.execute(
        """SELECT p.id, p.name FROM memberships m JOIN profiles p ON p.id = m.profile_id
           WHERE m.user_id=? AND m.role='owner' ORDER BY p.name COLLATE NOCASE""", (uid,)).fetchall()
        if not dbm.active_owners(db, r["id"], excluding=uid)]


def remove(db, uid, hand_to=None):
    """Delete an account for good: its sessions, known browsers, recovery codes, passkeys and memberships go with it (the
    schema cascades); its activity entries stay, under its old name. hand_to (another account's id) first becomes
    owner of the profiles this one was the only active owner of. Returns {"username", "handed_over": [names]}."""
    from . import whats_new
    handed = []
    with (nullcontext() if db.in_transaction else dbm.transaction(db)):
        u = db.execute("SELECT username FROM users WHERE id=?", (uid,)).fetchone()
        end_lost_access(db)   # before hand_to is given profiles: their links and feeds left from an earlier loss stay ended
        if hand_to is not None:
            for pid, name in sole_owned(db, uid):
                db.execute("""INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'owner')
                              ON CONFLICT(user_id, profile_id) DO UPDATE SET role='owner'""", (hand_to, pid))
                whats_new.start(db, hand_to, pid)   # (#1670) nothing already there is new to them
                handed.append(name)
        db.execute("DELETE FROM users WHERE id=?", (uid,))
        drop_tickets(db, uid)
        end_lost_access(db)   # its links, now made by no one (the schema cascades its feeds)
    return {"username": u["username"], "handed_over": handed}


def two_factor_required(db):
    return dbm.meta_get(db, "require_2fa") == "1"


def claim_unowned(db, uid):
    """Make uid the owner of every profile nobody has access to yet (the records already on a new install), and
    finish first-time setup. Returns those profile ids."""
    from . import whats_new
    pids = [r[0] for r in db.execute("SELECT id FROM profiles WHERE id NOT IN (SELECT profile_id FROM memberships) ORDER BY id")]
    for pid in pids:
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'owner')", (uid, pid))
        whats_new.start(db, uid, pid)   # (#1670) the records already there aren't new to them
    forget_setup_code(db)
    return pids
