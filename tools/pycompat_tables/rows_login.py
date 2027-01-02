"""rows_login: what 0.4.2 reads and writes of accounts, sessions, known browsers, recovery codes, passkeys and a sign-in
provider's identities (server/main.py, accounts.py, passkeys.py, oidc.py), by its own functions, one step after the
other on one database: a script first, then as many drawn steps as asked for. The steps are _rows.py's, and of each
table those named below after what takes them. Made-up names, tokens and codes alone."""
from pycompat_tables import _rows
from pycompat_tables._rows import made

CRATE = "store"
STEPS = 300
ISSUER = "https://id.example.com/"
SITE = "records.example.com"
TOTP = "JBSWY3DPEHPK3PXP"
TOKENS = [f"{i:02}-made-up-token-of-a-session" for i in range(8)]
BROWSERS = [f"{i:02}-made-up-token-of-a-browser" for i in range(4)]
# values as the store crate sealed them: an identity's name, "Robin Éxample", and an authenticator's secret
RUST_NAME = "enc:1:Yw3NKQFjrT2axVEqJEaoGCnTTKufJhrfmaXOyt3oViXDJAwxJW8P4PPVxg4biQ=="
RUST_TOTP = "enc:1:Yw3NKQclkhzjnAvWZwvHMLsB5rImfO2gAmQkRmTsJg8TNsU18F5Urn+25ZdEcZAt"


def lines():
    return made("rows_login")


def steps(rig, rng, count):
    from starlette.requests import Request
    from starlette.responses import Response
    from server import accounts, alerts, crypto, main, oidc, passkeys, security, twofactor
    db = rig.db

    class Drawn(_rows.Counted):
        def choice(self, of):
            self.n += 1
            return of[self.n * 7 % len(of)]

    twofactor.secrets, passkeys.secrets, security._pepper = Drawn(), Drawn(), bytes(32)
    minted = []
    security.new_token = lambda: minted.pop()
    cfg = {"issuer": ISSUER, "client_id": "made-up", "only": False, "label": "Provider", "changed": 0, "acr": "", "scopes": ""}
    oidc.load = lambda of: dict(cfg)
    alerts.TOTAL = alerts.PER_SOURCE = 1   # any failure makes the notice, which is then compared whole

    def request(session=None, browser=None, background=False):
        cookies = [f"{main.config.session_cookie(False)[0]}={session}"] if session else []
        cookies += [f"{main.config.DEVICE_COOKIE}={browser}"] if browser else []
        headers = [(b"cookie", "; ".join(cookies).encode()), (b"user-agent", b"A made-up browser")]
        headers += [(main.BACKGROUND.encode(), b"1")] if background else []
        return Request({"type": "http", "method": "GET", "path": "/", "scheme": "http", "headers": headers,
                        "query_string": b"", "client": ("192.0.2.1", 1), "server": ("localhost", 80)})

    def off(uid, passkeys_too=False):
        accounts.turn_off_2fa(db, uid, passkeys_too)

    def account(uid):
        return db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()

    def start(uid, token, idp, checked, browser):
        args = [uid, token, rig.now, None, "192.0.2.1", "A made-up browser", None, idp,
                browser and security.token_hash(browser)]

        def run():
            minted.append(token)
            main._start_session(request(), Response(), db, uid, idp_mfa=idp, checked_at=checked, device_hash=args[8])
            r = db.execute("SELECT id, expires, verified_at FROM sessions WHERE token_hash=?",
                           (security.token_hash(token),)).fetchone()
            args[3], args[6] = r["expires"], r["verified_at"]
            return r["id"]
        rig.step("session.add", args, run)

    def session(token, background=False):
        def run():
            s = main._session(request(token, background=background), db)
            return None if s is None else {
                "sid": s["sid"], "user": s["id"], "name": s["username"], "admin": bool(s["is_admin"]),
                "created": s["s_created"], "expires": s["expires"], "verified": s["verified_at"],
                "idp": bool(s["idp_mfa"]), "stepped": s["stepped_at"], "device": s["device_hash"],
                "must": bool(s["must_change_pw"]), "temp": s["temp_pw_expires"],
                "totp": crypto.dec(s["totp_secret"]) if s["totp_secret"] else None,
                "second": bool(accounts.has_second_factor(db, s))}
        rig.step("session.read", [rig.now, token, background], run)

    def sessions(uid):
        s = db.execute("SELECT id AS sid, * FROM users WHERE id=?", (uid,)).fetchone()
        s = {**dict(s), "sid": 0, "idp_mfa": 0}
        life = main._lifetime(db, s)
        idle = main.config.setting("SESSION_IDLE_MINUTES") * 60
        rig.step("session.list", [rig.now, uid, life, idle],
                 lambda: [{k: v for k, v in r.items() if k != "current"} for r in main.sessions(s=s, db=db)])

    def in_hand(token):
        return db.execute("SELECT s.id AS sid, s.device_hash, u.* FROM sessions s JOIN users u ON u.id=s.user_id "
                          "WHERE s.token_hash=?", (security.token_hash(token),)).fetchone()

    def remember(uid, browser, new):
        args = [uid, None, rig.now, rig.now - main.config.DEVICE_DAYS * 86400]

        def run():
            minted.append(new)
            args[1] = main._remember_device(request(browser=browser), Response(), db, uid)
            minted.clear()
        rig.step("device.remember", args, run)

    def known(browser, uid, any_account=False):
        since = rig.now - main.config.DEVICE_DAYS * 86400
        rig.step("device.known", [browser, since, None if any_account else uid], lambda: main._known_device(
            request(browser=browser), db, account(uid), any_account=any_account) is not None)

    def codes(uid):
        args = [uid, None]

        def run():
            made_codes = accounts.new_recovery_codes(db, uid)
            args[1] = [r[0] for r in db.execute("SELECT code_hash FROM recovery_codes WHERE user_id=? ORDER BY rowid", (uid,))]
            assert len(made_codes) == len(args[1])
        rig.step("code.replace", args, run)

    def unused(uid):
        rig.step("code.unused", [uid], lambda: [r[0] for r in db.execute(
            "SELECT code_hash FROM recovery_codes WHERE user_id=? AND used_at IS NULL", (uid,))])

    def spend(uid, hashed):   # (main.login_code)
        rig.step("code.spend", [rig.now, uid, hashed], lambda: bool(db.execute(
            "UPDATE recovery_codes SET used_at=? WHERE user_id=? AND code_hash=? AND used_at IS NULL",
            (rig.now, uid, hashed)).rowcount))

    def add_passkey(uid, cid, key, site, name):   # (passkeys.register)
        args = [uid, cid, key, 0, site, name, '["internal", "hybrid"]', rig.now]
        rig.step("passkey.add", args, lambda: db.execute(
            "INSERT INTO passkeys(user_id, credential_id, public_key, sign_count, rp_id, name, transports, created) "
            "VALUES(?,?,?,?,?,?,?,?)", (uid, cid, bytes.fromhex(key), 0, site, name, args[6], rig.now)).lastrowid)

    def keys():
        rig.step("passkey.rows", [], lambda: [list(r) for r in db.execute(
            "SELECT id, user_id, credential_id, lower(hex(public_key)), sign_count, rp_id, name, transports, created, "
            "last_used FROM passkeys ORDER BY id")])

    def passkeys_of(uid, site):
        rig.step("passkey.list", [uid], lambda: [{k: v for k, v in r.items() if k != "here"}
                                                 for r in passkeys.listing(db, uid, site)])
        rig.step("passkey.sites", [uid], lambda: passkeys.sites(db, uid))
        rig.step("passkey.count", [uid], lambda: passkeys.count(db, uid))
        rig.step("passkey.of_site", [uid, site], lambda: [r[0] for r in db.execute(
            "SELECT credential_id FROM passkeys WHERE user_id=? AND rp_id=?", (uid, site))])

    def read_passkey(cid, site):   # (passkeys.authenticate)
        def run():
            r = db.execute("SELECT * FROM passkeys WHERE credential_id=? AND rp_id=?", (cid, site)).fetchone()
            return r and [r["id"], r["user_id"], r["public_key"].hex(), r["sign_count"], r["name"]]
        rig.step("passkey.read", [cid, site], run)

    def handle(uid):
        args = [uid, None]

        def run():
            args[1] = passkeys._handle(db, uid)
            return args[1]
        rig.step("handle.give", args, run)

    def link(uid, sub, name, by):
        def run():
            try:
                return oidc.link(db, uid, ISSUER, sub, name, by)
            except oidc.OidcError as e:
                return "another" if "has an identity" in str(e) else "held" if "this account" in str(e) else "held elsewhere"
        rig.step("identity.link", [rig.now, uid, oidc.issuer_key(ISSUER), sub, name, by], run)

    def identities(uid):
        def run():
            return [{"id": r["id"], "subject": r["subject"], "name": r["name"], "created": r["created"],
                     "last_used": r["last_used"], "linked_by": r["linked_by"]} for r in oidc.listing(db, uid, cfg)]
        rig.step("identity.list", [uid], run)
        rig.step("identity.count", [uid, oidc.issuer_key(ISSUER)], lambda: oidc.current_count(db, uid))

    def asked(sub, uid):
        rig.step("identity.account", [oidc.issuer_key(ISSUER), sub], lambda: oidc.account_for(db, ISSUER, sub))
        rig.step("identity.still", [oidc.issuer_key(ISSUER), sub, uid], lambda: oidc.still_linked(db, ISSUER, sub, uid))

    def listed():
        def run():
            rows = main.users(s=None, db=db)
            return [{k: v for k, v in r.items() if k != "oidc"} for r in rows]
        rig.step("account.list", [rig.now, twofactor.STOP_AFTER], run)

    def named(typed):
        def run():
            u = accounts.named(db, typed)
            return u and {"id": u["id"], "name": u["username"], "admin": bool(u["is_admin"]), "disabled": bool(u["disabled"]),
                          "must": bool(u["must_change_pw"]), "temp": u["temp_pw_expires"], "hash": u["pw_hash"],
                          "step": u["totp_last_step"], "fails": u["totp_fails"]}
        rig.step("account.named", [typed], run)

    def second(uid):
        def run():
            minted.append("a-made-up-ticket")
            found = main.second_step(db, account(uid), "password")
            minted.clear()
            return found and found["methods"]
        rig.step("second.step", [uid], run)

    def admins(without):   # (main._remove_check, _edit_check)
        rig.step("admins.count", [without], lambda: db.execute(
            "SELECT COUNT(*) FROM users WHERE is_admin=1 AND disabled=0" + ("" if without is None else " AND id<>?"),
            () if without is None else (without,)).fetchone()[0])

    def failure(ip, uid, step):
        rig.step("failure.add", [rig.now, ip, uid, step, rig.now - alerts.KEEP_DAYS * 86400],
                 lambda: alerts.record(ip, uid, step), alone=False)

    def notice():
        since = max(rig.now - alerts.WINDOW, 0)
        rig.step("failure.notice", [since, alerts.TOP, alerts.CHECK], lambda: alerts.notice(db))

    rig.sql("INSERT INTO users(id, username, pw_hash, created) VALUES(3, 'Wé', 'x', 0), (4, 'gone', 'x', 0)")
    rig.sql("UPDATE users SET is_admin=1, pw_hash='made-up-hash' WHERE id=1")
    rig.sql(f"UPDATE users SET totp_secret='{crypto.enc(TOTP)}', totp_fails=2, pw_short=1 WHERE id=2")

    # sessions
    start(1, TOKENS[0], False, True, BROWSERS[0])
    rig.now += 5
    start(2, TOKENS[1], False, False, None)
    start(1, TOKENS[2], True, rig.now - 100, BROWSERS[1])
    start(4, TOKENS[3], False, True, None)
    start(1, TOKENS[4], False, True, None)
    start(2, TOKENS[5], False, True, None)
    rig.sql("UPDATE users SET disabled=1 WHERE id=4")
    rig.rows("sessions")
    rig.now += 120
    for token in (TOKENS[0], TOKENS[1], TOKENS[2], TOKENS[3], TOKENS[7]):
        session(token)
    session(TOKENS[4], background=True)
    rig.rows("sessions")
    sessions(1)
    sessions(2)
    s = in_hand(TOKENS[0])
    rig.step("session.verified", [rig.now, s["sid"], True], lambda: bool(main._verified(db, s, stepped=True)["ok"]))
    rig.step("session.verified", [rig.now + 1, s["sid"], False],
             lambda: bool(db.execute("UPDATE sessions SET verified_at=? WHERE id=?", (rig.now + 1, s["sid"])).rowcount))
    session(TOKENS[0])
    for sid, uid in ((2, 1), (6, 2), (6, 2)):
        rig.step("session.end_own", [uid, sid], lambda sid=sid, uid=uid: bool(
            db.execute("DELETE FROM sessions WHERE id=? AND user_id=?", (sid, uid)).rowcount))
    rig.step("session.end_token", [TOKENS[4]], lambda: bool(
        db.execute("DELETE FROM sessions WHERE token_hash=?", (security.token_hash(TOKENS[4]),)).rowcount))
    rig.rows("sessions")

    # known browsers
    remember(1, None, BROWSERS[0])
    remember(2, BROWSERS[0], "unused")
    remember(1, BROWSERS[1], BROWSERS[1])
    remember(1, BROWSERS[2], BROWSERS[2])
    rig.rows("devices")
    for browser, uid in ((BROWSERS[0], 1), (BROWSERS[0], 2), (BROWSERS[1], 2), (BROWSERS[3], 1)):
        known(browser, uid)
        known(browser, uid, any_account=True)
    s = in_hand(TOKENS[0])
    rig.step("signins.end_others", [1, s["sid"], s["device_hash"]], lambda: accounts.end_other_sign_ins(db, s))
    rig.rows("sessions")
    rig.rows("devices")
    rig.now += main.config.DEVICE_DAYS * 86400 + 1
    known(BROWSERS[0], 1)
    remember(3, BROWSERS[0], BROWSERS[3])
    rig.rows("devices")
    start(2, TOKENS[6], False, True, None)   # every ended session goes first
    rig.rows("sessions")

    # recovery codes
    codes(2)
    codes(1)
    unused(2)
    first = db.execute("SELECT code_hash FROM recovery_codes WHERE user_id=2 ORDER BY rowid LIMIT 1").fetchone()[0]
    spend(2, first)
    spend(2, first)
    spend(1, first)
    unused(2)
    codes(2)
    rig.rows("recovery_codes")

    # passkeys
    add_passkey(1, "made-up-credential-one", "0102ff00", SITE, "Laptop")
    rig.now += 1
    add_passkey(1, "made-up-credential-two", "a5010203", "localhost", "Zoë's phone 🩺")
    rig.now += 1
    add_passkey(3, "made-up-credential-three", "00", SITE, "Key")
    for uid in (1, 2, 3):
        passkeys_of(uid, SITE)
    read_passkey("made-up-credential-one", SITE)
    read_passkey("made-up-credential-one", "localhost")
    rig.step("passkey.used", [rig.now, 1, 0, 7], lambda: bool(db.execute(
        "UPDATE passkeys SET sign_count=?, last_used=? WHERE id=?", (7, rig.now, 1)).rowcount))
    rig.step("passkey.rename", [1, 2, "Old phone"], lambda: bool(
        db.execute("UPDATE passkeys SET name=? WHERE id=? AND user_id=?", ("Old phone", 2, 1)).rowcount))
    rig.step("passkey.rename", [3, 2, "Not mine"], lambda: bool(
        db.execute("UPDATE passkeys SET name=? WHERE id=? AND user_id=?", ("Not mine", 2, 3)).rowcount))
    keys()
    handle(1)
    handle(1)
    handle(3)
    rig.rows("users")
    listed()

    # whether signing in takes a second step, and how many admins there are
    for uid in (1, 2, 3, 4):
        second(uid)
    rig.sql("UPDATE users SET totp_fails=100 WHERE id=2")
    second(2)
    listed()
    for without in (None, 1, 2):
        admins(without)

    # a second step turned off
    rig.step("second.off", [2, False], lambda: off(2))
    rig.step("second.off", [1, True], lambda: off(1, True))
    second(1)
    for table in ("users", "sessions", "devices", "recovery_codes"):
        rig.rows(table)
    keys()

    # one-time passwords
    rig.step("password.temporary", [rig.now, 3, "made-up-one-time-hash"],
             lambda: accounts.set_temp_password(db, 3, pw="made-up", pw_hash="made-up-one-time-hash") and None)
    rig.rows("users")
    for typed in ("u", "U", "v", "  Wé ", "wé", "gone", "nobody"):
        named(typed)

    # a sign-in provider's identities
    link(1, "subject-one", "robin@example.com", None)
    link(2, "subject-two", None, 1)
    link(1, "subject-one", None, None)
    link(2, "subject-one", None, None)
    link(1, "subject-three", None, None)
    link(4, "subject-four", "", 1)
    rig.rows("oidc_identities")
    for sub, uid in (("subject-one", 1), ("subject-one", 2), ("subject-four", 4), ("no-one", 1)):
        asked(sub, uid)
    rig.now += 60
    rig.step("identity.used", [rig.now, oidc.issuer_key(ISSUER), "subject-two", "Sam Example"],
             lambda: oidc.used(db, ISSUER, "subject-two", "Sam Example"))
    rig.step("identity.used", [rig.now, oidc.issuer_key(ISSUER), "subject-one", None],
             lambda: oidc.used(db, ISSUER, "subject-one"))
    rig.rows("oidc_identities")

    # what the store crate sealed, read by 0.4.2
    rig.sql(f"UPDATE oidc_identities SET name='{RUST_NAME}' WHERE id=1")
    rig.sql(f"UPDATE users SET totp_secret='{RUST_TOTP}' WHERE id=2")
    for uid in (1, 2, 4):
        identities(uid)
    start(2, TOKENS[7], False, True, None)
    session(TOKENS[7])
    listed()
    for uid, iid in ((2, 1), (1, 1), (4, 3)):
        rig.step("identity.unlink", [uid, iid], lambda uid=uid, iid=iid: unlinked(db, uid, iid))
    rig.rows("oidc_identities")

    # the sign-ins that failed
    notice()
    for n in range(12):
        rig.now += 1
        failure(f"192.0.2.{n % 5}", [1, 2, None, 2][n % 4], ["password", "code", "check password"][n % 3])
    notice()
    rig.now += alerts.KEEP_DAYS * 86400
    failure("192.0.2.9", 1, "password")
    notice()

    # steps drawn
    handed = []

    def held():
        return rng.choice(handed[-12:] or [TOKENS[7]])

    def enabled(uid):
        return not account(uid)["disabled"]

    for n in range(count):
        rig.now += rng.choice([0, 1, 1, 30, 61, 120] if rng.random() < .95 else [3600, 13 * 3600, 2 * 86400, 31 * 86400])
        uid, what = rng.choice([1, 2, 3, 4]), rng.randrange(40)
        browser, cid = rng.choice(BROWSERS), f"drawn-credential-{rng.randrange(8)}"
        sub = f"drawn-subject-{rng.randrange(6)}"
        s = in_hand(held())
        if what < 6:
            if enabled(uid):
                handed.append(f"drawn-{n:05}-made-up-token-of-a-session")
                start(uid, handed[-1], rng.random() < .2, rng.choice([True, False, rig.now - 50]),
                      rng.choice([None, browser]))
        elif what < 10:
            session(held(), background=rng.random() < .3)
        elif what == 10:
            sessions(uid)
        elif what == 11:
            sid = s["sid"] if s and rng.random() < .8 else rng.randrange(1, 40)
            who = s["id"] if s and rng.random() < .8 else uid
            rig.step("session.end_own", [who, sid], lambda: bool(
                db.execute("DELETE FROM sessions WHERE id=? AND user_id=?", (sid, who)).rowcount))
        elif what == 12:
            token = held()
            rig.step("session.end_token", [token], lambda: bool(
                db.execute("DELETE FROM sessions WHERE token_hash=?", (security.token_hash(token),)).rowcount))
        elif what == 13 and s:
            rig.step("signins.end_others", [s["id"], s["sid"], s["device_hash"]],
                     lambda: accounts.end_other_sign_ins(db, s))
        elif what == 14 and s:
            rig.step("session.verified", [rig.now, s["sid"], True],
                     lambda: bool(main._verified(db, s, stepped=True)["ok"]))
        elif what < 17:
            remember(uid, rng.choice([None, browser]), rng.choice([b for b in BROWSERS]) if rng.random() < .1
                     else f"drawn-{n:05}-made-up-token-of-a-browser")
        elif what < 19:
            known(browser, uid, any_account=rng.random() < .5)
        elif what == 19:
            codes(uid)
        elif what == 20:
            unused(uid)
        elif what == 21:
            hashes = [r[0] for r in db.execute("SELECT code_hash FROM recovery_codes WHERE user_id=?", (uid,))]
            if hashes:
                spend(uid if rng.random() < .8 else 1, rng.choice(hashes))
        elif what == 22:
            if not db.execute("SELECT 1 FROM passkeys WHERE credential_id=?", (cid,)).fetchone():
                add_passkey(uid, cid, f"{n % 256:02x}", rng.choice([SITE, "localhost"]), f"Key {n}")
        elif what == 23:
            passkeys_of(uid, rng.choice([SITE, "localhost"]))
            read_passkey(cid, rng.choice([SITE, "localhost"]))
        elif what == 24:
            r = db.execute("SELECT id, sign_count FROM passkeys WHERE credential_id=?", (cid,)).fetchone()
            if r:
                to = 0 if not r["sign_count"] and rng.random() < .4 else r["sign_count"] + rng.randrange(1, 4)
                rig.step("passkey.used", [rig.now, r["id"], r["sign_count"], to], lambda: bool(db.execute(
                    "UPDATE passkeys SET sign_count=?, last_used=? WHERE id=?", (to, rig.now, r["id"])).rowcount))
        elif what == 25:
            pk = rng.randrange(1, 12)
            rig.step("passkey.rename", [uid, pk, f"Renamed {n}"], lambda: bool(db.execute(
                "UPDATE passkeys SET name=? WHERE id=? AND user_id=?", (f"Renamed {n}", pk, uid)).rowcount))
        elif what == 26:
            handle(uid)
        elif what == 27:
            link(uid, sub, rng.choice([None, "", f"name-{n}@example.com"]), rng.choice([None, 1]))
        elif what == 28:
            identities(uid)
            asked(sub, uid)
        elif what == 29:
            rig.step("identity.used", [rig.now, oidc.issuer_key(ISSUER), sub, f"Name {n}"],
                     lambda: oidc.used(db, ISSUER, sub, f"Name {n}"))
        elif what == 30:
            iid = rng.randrange(1, 12)
            rig.step("identity.unlink", [uid, iid], lambda: unlinked(db, uid, iid))
        elif what == 31:
            second(uid)
        elif what == 32:
            if rng.random() < .4:
                too = rng.random() < .5
                rig.step("second.off", [uid, too], lambda: off(uid, too))
        elif what == 33:
            rig.sql(f"UPDATE users SET totp_secret='{crypto.enc(TOTP)}', totp_fails={rng.choice([0, 99, 100, 101])}, "
                    f"pw_short={rng.randrange(2)} WHERE id={uid}")
        elif what == 34:
            rig.sql(f"UPDATE users SET disabled={int(rng.random() < .3)}, is_admin={rng.randrange(2)} WHERE id={uid}")
        elif what == 35:
            admins(rng.choice([None, uid]))
            listed()
        elif what == 36:
            rig.step("password.temporary", [rig.now, uid, f"drawn-hash-{n}"],
                     lambda: accounts.set_temp_password(db, uid, pw="made-up", pw_hash=f"drawn-hash-{n}") and None)
        elif what == 37:
            named(rng.choice(["u", "U", "v", "Wé", "gone", "nobody"]))
        elif what == 38:
            failure(f"192.0.2.{rng.randrange(6)}", rng.choice([None, uid]), rng.choice(["password", "code", "check code"]))
        else:
            notice()
        if n % 25 == 24:
            for table in ("users", "sessions", "devices", "recovery_codes", "oidc_identities"):
                rig.rows(table)
            keys()


def unlinked(db, uid, iid):
    """(routes_oidc._unlink) What it says was unlinked, or None"""
    from fastapi import HTTPException
    from server import routes_oidc
    try:
        return routes_oidc._unlink(db, uid, iid)
    except HTTPException:
        return None
