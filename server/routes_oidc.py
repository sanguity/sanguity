"""Sign in with OIDC (#1109; oidc.py has the flow and the checks). The routes:

  GET    /api/login/oidc                  anyone: {"label", "only"} of the provider set up, or {"label": null}
  POST   /api/login/oidc/start            anyone: {"url"}, the provider's authorization address; sets the browser cookie
  POST   /api/login/oidc/return           {state, code, error?} from the sign-in page the provider sent the browser back
                                          to: signed in (as a password sign-in is), the second step asked for, or, for a
                                          link started below, the identity linked
  GET    /api/me/oidc                     settled: the provider's name, and this account's linked identities
  POST   /api/me/oidc/start               settled, {password}: {"url"}, to link this account's identity (the password as
                                          adding a passkey asks it; with OIDC only, a code's, a passkey's or the provider's
                                          fresh check instead, main._password)
  POST   /api/me/reauth/oidc/start        settled: {"url"}, the fresh check at the provider (signed in again there now)
  DELETE /api/me/oidc/{iid}               settled, after the fresh check: unlink one (signs out every other sign-in)
  GET    /api/settings/install/oidc       admin: Accounts and sign-in → Sign-in provider, its client secret only as where it's from
  PUT    /api/settings/install/oidc       admin, after the fresh check: a change (each logged; the secret by name only)
  POST   /api/settings/install/oidc/test  admin: Test connection, the discovery document and the JWKS read again
  POST   /api/users/{uid}/oidc            admin, after the fresh check: link an identity to an account by its subject
  DELETE /api/users/{uid}/oidc/{iid}      admin, after the fresh check: unlink one (the account signed out everywhere)

A sign-in ends in main._start_session as a password's does: the sign-in lengths, the device cookie, the security log
(login.ok method "oidc", or "oidc + code", "oidc + passkey"), fresh only as the ID token's auth_time says (#1187). A
failure once the code reached the provider is login.fail, step "oidc", counted as a passkey's is: a browser known here
on its own, any other with its address; one before (oidc.OidcError.counted False) is only logged, login.refused. An
identity linked to no account is refused plainly, and no account is made."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from . import accounts, activity, config, crypto, db as dbm, general, oidc, passkeys, security as sec
from .main import (_audit, _client_ip, _known_device, _password, _remember_device, _request_host, _same_site, _secure,
                   _session, _session_holds, _start_session, _verified, admin, fresh, get_db, must_change, second_step, settled)

router = APIRouter()


def _refused(e):
    return HTTPException(e.status, str(e))


def _page_origin(request):
    """The page's own address, where no public address is set: the Origin the browser sent (the cross-site check
    passed it), else the address this request reached."""
    origin = request.headers.get("origin")
    if origin and _same_site(origin, request):
        return origin.rstrip("/") + config.url_base()   # (#1159) the page's address, with the URL base
    return f"{request.url.scheme}://{_request_host(request)}" + config.url_base()


def _cookie(request, base=oidc.BROWSER_COOKIE):
    """(name, path) of the browser cookie: over HTTPS __Host-sanguity_oidc at /, which no other name or plain-HTTP
    page can set (#1109's review: one planted for /api/login/oidc would bind a sign-in to someone else's), as the
    session cookie's (config.session_cookie); over plain HTTP, sanguity_oidc for /api/login/oidc only. base
    oidc.SIGNED_OUT_COOKIE: the mark Log out and a session's start set (#1526, #1641), named and placed the same way."""
    s = config.cookie_suffix()   # (#1159's re-review) named for the URL base, as the session's
    if _secure(request):   # (#1159's review) __Host- at /, under a URL base too, as the session's
        return "__Host-" + base + s, "/"
    return base + s, config.url_base() + oidc.COOKIE_PATH


def signed_out(request, response, db, life=0):
    """Where a provider is set up, mark this browser so its sign-ins there send prompt=login for life seconds and
    SIGNED_OUT_DAYS more: at Log out (#1526), and (#1641) whenever a session starts (main._start_session, life its
    length), so a sign-in after it ended any way (expired, idle, revoked, Log out) asks too. Logging out or being
    signed out here doesn't log out at the provider, which on a shared browser would otherwise send the next person
    straight back as the last one. Only the browser holds the mark."""
    if oidc.configured(oidc.load(db)):
        name, path = _cookie(request, oidc.SIGNED_OUT_COOKIE)
        response.set_cookie(name, "1", max_age=life + oidc.SIGNED_OUT_DAYS * 86400, path=path, httponly=True,
                            samesite="strict", secure=_secure(request))


def _begin(db, request, response, purpose, s=None):
    out = purpose == "login" and bool(config.cookie(request, _cookie(request, oidc.SIGNED_OUT_COOKIE)[0]))
    try:
        url, browser = oidc.start(db, purpose, _page_origin(request), uid=s and s["id"], sid=s and s["sid"],
                                  who=s, ip=_client_ip(request), signed_out=out)
    except oidc.OidcError as e:
        raise _refused(e) from None
    name, path = _cookie(request)
    response.set_cookie(name, browser, max_age=oidc.STATE_TTL, path=path, httponly=True, samesite="strict", secure=_secure(request))
    return {"url": url}


@router.get("/api/login/oidc")
def provider(db=Depends(get_db)):
    """For the sign-in page: the button's name, and whether it's the only way in. Nothing is contacted."""
    return oidc.brief(db) or {"label": None, "only": False}


@router.post("/api/login/oidc/start")
def login_start(request: Request, response: Response, db=Depends(get_db)):
    return _begin(db, request, response, "login")


class Return(BaseModel):
    state: Optional[str] = None
    code: Optional[str] = None
    error: Optional[str] = None


@router.post("/api/login/oidc/return")
def login_return(body: Return, request: Request, response: Response, db=Depends(get_db)):
    ip = _client_ip(request)
    keys = sec.oidc_keys(ip, _known_device(request, db, None, any_account=True))
    if (w := sec.throttle.wait(*keys)):
        _audit("login.throttled", request, step="oidc")
        raise HTTPException(429, f"Too many failed sign-ins. Try again in {w} seconds.", headers={"Retry-After": str(w)})
    name, path = _cookie(request)
    response.delete_cookie(name, path=path, httponly=True, samesite="strict", secure=_secure(request))
    try:
        entry, claims, mfa = oidc.finish(db, (body.state or "")[:200], body.code, config.cookie(request, name), body.error, ip=ip)
    except oidc.OidcError as e:
        if not e.counted:   # (#1187's review) a state that matches nothing, or never reached the provider: neither
            # counted nor kept as a failed sign-in (alerts.record), which anyone could add without limit; logged only
            _audit("login.refused", request, warn=False, step="oidc", reason=str(e)[:200])
            raise _refused(e) from None
        if e.status < 500:   # (a provider that didn't answer isn't the person's wrong try)
            sec.throttle.fail(*keys)
        _audit("login.fail", request, step="oidc", reason=str(e)[:200])
        raise _refused(e) from None
    issuer, sub, label = entry["issuer"], claims["sub"], oidc.load(db)["label"]
    # (#1641) the mark stays: the session this starts sets it again (_start_session), and one not started leaves it
    if entry["purpose"] == "link":
        return _linked(db, request, response, entry, issuer, sub, claims)
    if entry["purpose"] == "reauth":
        return _reauthed(db, request, response, entry, issuer, sub, claims)
    uid = oidc.account_for(db, issuer, sub)
    u = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() if uid else None
    unlinked = (f"Your {label} identity isn't linked to an account here. Sign in another way and link it under "
                "Settings → You → Sign-in and security, or ask an admin to link it to your account.")
    if not u or u["disabled"]:
        sec.throttle.fail(*keys)
        _audit("login.fail", request, u, step="oidc", reason="disabled" if u else "identity not linked")
        raise HTTPException(401, "That account can't sign in." if u else unlinked)
    oidc.used(db, issuer, sub, oidc.shown_name(claims))
    with dbm.transaction(db):   # (#1568's review) asked and started at once, as a password sign-in (main.login)
        # (#1727's review) with the identity still linked and the account enabled: unlinked meanwhile, refused as an
        # identity not linked is, as it would be after; else the unlink's sign-out ends this session
        if (linked := oidc.still_linked(db, issuer, sub, u["id"])):
            if not mfa and (step := second_step(db, u, "oidc", oidc.signed_in_at(claims), identity=(issuer, sub))):   # the provider didn't say two factors: the account's own, now
                return {**step, "username": u["username"]}
            device = _remember_device(request, response, db, u["id"])
            # (#1187) fresh only as long as the provider says it signed its person in: a browser it sent straight back on an
            # old session there (Log out, then Sign in with…) passes no fresh check with nothing typed
            _start_session(request, response, db, u["id"], "oidc" + (" (the provider's two factors)" if mfa else ""), idp_mfa=mfa,
                           checked_at=oidc.signed_in_at(claims), device_hash=device)
    if not linked:   # (outside the transaction: a failed sign-in is kept on a connection of its own, alerts.record)
        sec.throttle.fail(*keys)
        _audit("login.fail", request, u, step="oidc", reason="identity unlinked or account disabled while checked")
        raise HTTPException(401, unlinked)
    return {"must_change_pw": must_change(db, u), "username": u["username"]}


def _here(db, request, response, entry, what):
    """The session that started a link or a fresh check, still signed in here. Its person just signed in at the
    provider in this browser, so (#1641's review) the browser is marked as at a session's start, for what's left of
    it: one from before the provider was set up had no mark."""
    s = _session(request, db)
    if not s or s["sid"] != entry["sid"] or s["id"] != entry["uid"]:
        raise HTTPException(401, f"You're signed out of Sanguity here, so {what}. Sign in, then try again.")
    signed_out(request, response, db, max(0, s["expires"] - dbm.now()))
    return s


def _reauthed(db, request, response, entry, issuer, sub, claims):
    """The fresh check at the provider: signed in again there just now (oidc.finish checked auth_time), as an identity
    linked to this session's account. It stands in for the password while OIDC only is on (main._password)."""
    s = _here(db, request, response, entry, "it couldn't confirm it's you")
    if oidc.account_for(db, issuer, sub) != s["id"]:
        _audit("reauth.fail", request, s, action="fresh check", step="oidc", reason="another identity")
        raise HTTPException(403, "That identity at the provider isn't the one linked to your account here.")
    oidc.used(db, issuer, sub, oidc.shown_name(claims))
    return {"reauth": True, **_verified(db, s, stepped=True)}


def _linked(db, request, response, entry, issuer, sub, claims):
    """The link started under Sign-in and security: for the session that started it, still signed in."""
    s = _here(db, request, response, entry, "the identity wasn't linked")
    name = oidc.shown_name(claims)
    def link(checked):   # (#1750) with the session confirmed: one ended since _here read it adds no way in
        iid = oidc.link(db, s["id"], issuer, sub, name)
        oidc.used(db, issuer, sub)   # (its sign-in at the provider just worked: may_go_only)
        activity.log(db, "oidc.link", s, detail={"name": name or sub}, ip=_client_ip(request))
        return iid
    try:
        iid = _session_holds(db, s, None, link)   # (no password typed here: link_start checked it)
    except oidc.OidcError as e:
        raise _refused(e) from None
    _audit("oidc.link", request, s, warn=False)
    return {"linked": iid, "name": name}


# ---------------------------------------------------------------- one's own identities

@router.get("/api/me/oidc")
def mine(s=Depends(settled), db=Depends(get_db)):
    return {"provider": oidc.brief(db), "identities": oidc.listing(db, s["id"])}


class Proof(BaseModel):
    password: str = ""


@router.post("/api/me/oidc/start")
def link_start(body: Proof, request: Request, response: Response, s=Depends(settled), db=Depends(get_db)):
    """Linking adds a way in, and its sign-ins may count as two factors: the password, as adding a passkey asks it
    (#590; #1109's review: a sign-in's fresh check alone let someone at the browser for a few minutes link their own);
    with OIDC only on, a fresh check with a code, a passkey or the provider instead (main._password)."""
    if not oidc.brief(db):
        raise HTTPException(404, "No sign-in provider is set up on this server.")
    _password(request, db, s, body.password, "link a sign-in provider")
    return _begin(db, request, response, "link", s)


@router.post("/api/me/reauth/oidc/start")
def reauth_start(request: Request, response: Response, s=Depends(settled), db=Depends(get_db)):
    """The fresh check at the provider (#1109's review): for an account with an identity linked there, signed in again
    now (prompt=login, max_age=0). Settled, not user: where two-factor sign-in is required and OIDC only is on, it's how
    an account with none confirms it's them to set one up."""
    if not oidc.brief(db):
        raise HTTPException(404, "No sign-in provider is set up on this server.")
    if not oidc.current_count(db, s["id"]):
        raise HTTPException(409, "No identity at the sign-in provider is linked to your account.")
    return _begin(db, request, response, "reauth", s)


def _last_way_in(db, uid, iid):
    """(#1109) With Sign in with OIDC only on, an account's last identity at the provider is its only way in."""
    cfg = oidc.load(db)
    if not oidc.only(db):
        return False
    r = db.execute("SELECT issuer FROM oidc_identities WHERE id=? AND user_id=?", (iid, uid)).fetchone()
    return bool(r) and r["issuer"] == oidc.issuer_key(cfg["issuer"]) and oidc.current_count(db, uid) == 1


def _unlink(db, uid, iid):
    r = db.execute("SELECT subject, name FROM oidc_identities WHERE id=? AND user_id=?", (iid, uid)).fetchone()
    if not r:
        raise HTTPException(404, "No such linked identity.")
    db.execute("DELETE FROM oidc_identities WHERE id=?", (iid,))
    return crypto.dec(r["name"]) if r["name"] else r["subject"]


@router.delete("/api/me/oidc/{iid}")
def unlink(iid: int, request: Request, s=Depends(settled), db=Depends(get_db)):
    """Unlink one of one's own: after the fresh check; every other sign-in of the account ends, as removing a passkey's
    does (a sign-in elsewhere may be the one it made)."""
    fresh(request, s, "unlink a sign-in provider")
    if _last_way_in(db, s["id"], iid):
        raise HTTPException(409, "This server signs in with its sign-in provider only, and this is your only identity "
                                 "there: unlinked, you couldn't sign in again. An admin can turn that off first.")
    def unlink_it(checked):   # (#1750's review) with the session confirmed: one ended meanwhile neither unlinks nor signs out
        name = _unlink(db, s["id"], iid)
        n = db.execute("DELETE FROM sessions WHERE user_id=? AND id<>?", (s["id"], s["sid"])).rowcount
        accounts.forget_other_devices(db, s)
        accounts.drop_tickets(db, s["id"])
        activity.log(db, "oidc.unlink", s, detail={"name": name}, ip=_client_ip(request))
        return n
    n = _session_holds(db, s, None, unlink_it)   # (no password typed here: the fresh check was)
    return {"ok": True, "signed_out_elsewhere": n}


# ---------------------------------------------------------------- Accounts and sign-in → Sign-in provider (admins)

def _install(db, request):
    cfg = oidc.load(db)
    origin = _page_origin(request)
    return {**{k: cfg[k] for k in oidc.FIELDS}, "only": oidc.only(db),   # (#1714: on, too, with the provider's file unreadable)
            "configured": oidc.configured(cfg), "secret": oidc.secret_source(db), "secret_env": config.managed_by(oidc.SECRET_ENV) or oidc.SECRET_ENV,
            "secret_elsewhere": oidc.secret_elsewhere(db),   # (#1553) the environment's, first sent to another issuer
            "managed": oidc.managed_vars(),
            "redirect_uri": oidc.redirect_uri(origin), "from_public_address": bool(config.public_address()),
            "hosts": oidc.hosts(db), "linked": db.execute("SELECT COUNT(*) FROM oidc_identities WHERE issuer=?",
                                                          (oidc.issuer_key(cfg["issuer"]),)).fetchone()[0]}


@router.get("/api/settings/install/oidc")
def install_get(request: Request, s=Depends(admin), db=Depends(get_db)):
    """The provider as set up, the client secret only as where it comes from (never its value), the redirect URI to
    register, whether this admin's own sign-in with it works yet (may_go_only), and where this install's environment is
    set (#1119: named where it sets the secret)."""
    return {**_install(db, request), "may_go_only": oidc.works_for(db, s["id"]),
            "settings_at": general.KINDS[general.deployment()]["settings"]}


class Provider(BaseModel):
    issuer: Optional[str] = None
    client_id: Optional[str] = None
    secret: Optional[str] = None   # a new client secret; "" removes it; absent keeps it
    label: Optional[str] = None
    scopes: Optional[str] = None
    acr: Optional[str] = None
    only: Optional[bool] = None


NAMES = {"issuer": "issuer", "client_id": "client ID", "label": "button's name", "scopes": "scopes", "acr": "acr for two factors"}


@router.put("/api/settings/install/oidc")
def install_put(body: Provider, request: Request, s=Depends(admin), db=Depends(get_db)):
    before = oidc.load(db)
    try:
        after = oidc.clean(before, body.model_dump(include=set(oidc.FIELDS)))
    except oidc.OidcError as e:
        raise _refused(e) from None
    if body.secret is not None and len(body.secret) > 2000:
        raise HTTPException(400, "The client secret is at most 2000 characters.")
    secret = body.secret.strip() if body.secret is not None else None
    held = oidc.managed_vars()   # (#1158, opt-in) what the environment manages isn't changed here
    if secret is not None and "secret" in held:
        raise HTTPException(409, f"The client secret is managed by the server's environment ({held['secret']}), so it can't be "
                                 "changed here. Change it there, or take it out to set it here.")
    for k, name in held.items():
        if k in oidc.FIELDS and getattr(body, k) is not None and after[k] != before[k] or k == "only" and body.only is not None and body.only != bool(before["only"]):
            raise HTTPException(409, f"The {NAMES.get(k, 'sign in with OIDC only')} is managed by the server's environment ({name}), so "
                                     f"it can't be changed here. Change it there, or take {name} out to change it here.")
    # (#1553) one saved for the issuer's old origin isn't sent to its new one: oidc.save removes it, even under the
    # environment's, and it's logged as removed
    dropped = secret is None and oidc.moved(before, after) and bool(dbm.meta_get(db, oidc.SECRET_META))
    changed = [k for k in oidc.FIELDS if after[k] != before[k]]
    if dropped or secret is not None and (secret or oidc.secret_source(db)):
        changed.append("secret")
    if body.only is not None and body.only != bool(before["only"]):
        changed.append("only")
    if not changed:
        return {**_install(db, request), "may_go_only": oidc.works_for(db, s["id"])}
    if before["only"] and oidc.configured(before) and set(changed) - {"label", "only"}:
        raise HTTPException(409, "Sign in with OIDC only is on: turn it off before changing the provider, so a change that "
                                 "doesn't work can't keep everyone out.")
    if body.only and "only" in changed:
        if not oidc.configured(after) or set(changed) - {"only", "label"}:
            raise HTTPException(409, "Save the provider and sign in with it first.")
        if not oidc.works_for(db, s["id"]):
            raise HTTPException(409, f"Sign in with {after['label']} yourself first: link your own identity under Settings → "
                                     "You → Sign-in and security (or sign in with it), so an OIDC-only server still lets you in.")
        if not (s["totp_secret"] or passkeys.count(db, s["id"]) or oidc.says_when(db)):   # (#1187's review)
            raise HTTPException(409, f"{after['label']} doesn't say when it signed you in (its ID token has no auth_time), so "
                                     "with OIDC only on nothing here could confirm it's you before a change that needs it. "
                                     "Turn on an authenticator app or add a passkey first, or set the provider to send auth_time "
                                     "and sign in with it again.")
    fresh(request, s, "change the sign-in provider")
    after["only"] = bool(body.only) if body.only is not None else bool(before["only"])
    with dbm.transaction(db):
        oidc.save(db, after, secret)
        for k in changed:
            detail = {"setting": "oidc." + k, "label": "Sign-in provider: " + NAMES.get(k, {"secret": "client secret",
                      "only": "sign in with OIDC only"}.get(k, k))}
            if k in oidc.FIELDS:
                detail.update({"from": before[k], "to": after[k]})
            elif k == "only":
                detail.update({"from": bool(before["only"]), "to": after["only"]})   # (the secret: by name only)
            activity.log(db, "settings.install", s, None, detail, _client_ip(request))
    _audit("oidc.settings", request, s, warn=False, changed=changed)
    return {**_install(db, request), "may_go_only": oidc.works_for(db, s["id"])}


@router.post("/api/settings/install/oidc/test")
def install_test(request: Request, s=Depends(admin), db=Depends(get_db)):
    """Test connection: the provider's discovery document and JWKS, read again (each contact in Outside connections)."""
    try:
        return oidc.test(db, s, _client_ip(request))
    except oidc.OidcError as e:
        raise _refused(e) from None


# ---------------------------------------------------------------- an account's identities (Install → Accounts)

class Subject(BaseModel):
    subject: str


@router.post("/api/users/{uid}/oidc")
def admin_link(uid: int, body: Subject, request: Request, s=Depends(admin), db=Depends(get_db)):
    """Link an identity to an account by its subject (the provider's user ID, its ID token's sub): its person can then
    sign in with the provider. A way into the account, so after the fresh check."""
    target = db.execute("SELECT id, username FROM users WHERE id=?", (uid,)).fetchone()
    if not target:
        raise HTTPException(404, "No such account.")
    cfg = oidc.load(db)
    if not oidc.configured(cfg):
        raise HTTPException(404, "No sign-in provider is set up on this server.")
    sub = body.subject.strip()
    if not 0 < len(sub) <= 255 or any(c.isspace() for c in sub):
        raise HTTPException(400, "The subject is the provider's ID for the person, with no spaces, at most 255 characters.")
    fresh(request, s, "link a sign-in provider")
    try:
        with dbm.transaction(db):
            iid = oidc.link(db, uid, cfg["issuer"], sub, by=s["id"])   # (its person told, on Sign-in and security, oidc.listing)
            activity.log(db, "oidc.link", s, detail={"username": target["username"], "name": sub}, ip=_client_ip(request))
    except oidc.OidcError as e:
        raise _refused(e) from None
    # in the security log as the account's event too: a way into it that its person didn't make (#1109's review)
    _audit("oidc.link", request, target, by=s["username"], subject=sub[:255])
    return {"id": iid}


@router.delete("/api/users/{uid}/oidc/{iid}")
def admin_unlink(uid: int, iid: int, request: Request, s=Depends(admin), db=Depends(get_db)):
    target = db.execute("SELECT id, username FROM users WHERE id=?", (uid,)).fetchone()
    if not target:
        raise HTTPException(404, "No such account.")
    if uid == s["id"] and _last_way_in(db, uid, iid):
        raise HTTPException(409, "This server signs in with its sign-in provider only, and this is your only identity "
                                 "there. Turn Sign in with OIDC only off first.")
    fresh(request, s, "unlink a sign-in provider")
    with dbm.transaction(db):
        name = _unlink(db, uid, iid)
        if uid != s["id"]:
            accounts.sign_out_everywhere(db, uid, feeds=False)
        activity.log(db, "oidc.unlink", s, detail={"username": target["username"], "name": name}, ip=_client_ip(request))
    return {"ok": True}
