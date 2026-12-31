"""Settings (settings.py, #35): the merged object the page reads, the Settings screen's sections, and changing or
resetting values. Who may change a value depends on its setting's scope: a profile's settings its owners and
editors, a user's settings that user (on any profile shared with them), the install's settings admins. Every
change passes main.guard's CSRF check like any other, and is logged: a profile's in its activity log, the others
as account events. A profile's or a person's values are never logged (they can hold lab names); only which setting
changed. An install setting's change (#1006) asks for the admin's fresh check (main.fresh: 403 reauth_required), on
either route, and its entry in the install log has the old and new values: none of the install's holds health
information or a secret (one that could, private, would be logged by name only). A whole value (a list, a map) that a
page made from the one it read is sent with that one, its version ("was", #923), and refused (409) if the setting
holds another by then: a change made since in another tab, or by someone else, is never lost under it. A setting kept by
profile (documents.views, documents 5) has its own route (routes_doccat.py), and these refuse it (404)."""
import functools, logging, os, secrets
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from . import accounts, activity, config, db as dbm, general, main, presets, server_settings, settings, updater
from .main import _client_ip, admin, fresh, get_db, need, note_admin, user

log = logging.getLogger("sanguity.settings")

router = APIRouter()
OWN_PAGE = "That setting is saved from its own page."


def _not_by_profile(d):
    """(404 in words) A setting kept by profile (documents 5, #1402: documents.views) is changed by its own route alone
    (PUT …/doc-views), never here: a whole value here would carry other profiles'. (Each route reads the definition
    itself, settings.get_def called from it: browser_check.py's #1730 and #1749 checks find a PUT's body that way.)"""
    if d.by_profile:
        raise HTTPException(404, OWN_PAGE)


def _check(db, s, pid, setting, role):
    if not settings.may_change(setting.scope, role, s["is_admin"]):
        raise HTTPException(403, {"profile": "Only the profile's owners and editors can change this.",
                                  "user": "You can't change this.",
                                  "install": "Only an admin can change this."}[setting.scope])
    if setting.scope == "profile":   # the role that may change it, not only one that reads it, is what's asked again where it's written
        need(db, s, pid, "editor")
    if setting.scope == "install" and accounts.admin_needs_second_factor(db, s):
        raise HTTPException(403, "admin_two_factor_required")
    if setting.scope == "install":
        note_admin(db, s)   # the admin's access asked again where it's written


def _held(db, d):
    """(#1006) What an install setting holds in the app: its saved value, else its default (the one in force is the
    default while saved values are left out)."""
    return settings.stored(db, "install").get(d.key, d.default)


def _values(d, old, new):
    """(#1006) The old and new value for the install log: by name only for a setting that could hold health
    information (private); none of the install's does, and none is a secret."""
    return {} if d.private else {"from": old, "to": new}


def _said(v):
    """What's typed to confirm, as compared: without commas or case, trimmed ("Trust everyone" is "trust everyone")."""
    return str("" if v is None else v).replace(",", "").strip().casefold()


def _confirmed(db, request, s, d, value, typed):
    """(#998) One rule for an install setting's change that must be confirmed first: its definition's confirm
    (settings.define(confirm=...): fewer days of activity kept, #1002; a shorter sign-in, #1001; the public addresses,
    #1000) says what the change does, confirm(db, before, after, request, s) -> None when there's nothing to ask, else
    {"count": how many it touches, "message": what it does, in words, "type": what's typed to confirm (the count
    unless it says), "title", "action": the question's and its red button's words, ...what more the page shows}; it may
    refuse the change outright instead (HTTPException), as the public addresses do a list the page's own address
    wouldn't pass. The change is made only with that typed back ("confirm", on a change or a reset alike); else
    refused, 409 {"code": "confirm", "message", "confirm": {...}}, for the page to ask with (admin.js confirmed()).
    Asked at this moment: a count grown since it was shown is asked again. Asked too where the value doesn't apply yet
    (#1042: saved values left out, SANGUITY_SAVED_SETTINGS=off, for a reset), from the value that applies once it
    does, the one saved here: else it would take effect then, unasked."""
    if not d.confirm:
        return
    later = config.saved_ignored()
    before = _held(db, d) if later or not d.env else settings.in_force(d.key)[0]
    goes = d.confirm(db, before, value, request, s)
    if not goes:
        return
    goes = {"type": str(goes["count"]), **goes}
    if later:
        goes["message"] += " Saved settings are left out while SANGUITY_SAVED_SETTINGS=off is set: this takes effect once it's taken out."
    if _said(typed) != _said(goes["type"]):
        raise HTTPException(409, {"code": "confirm", "message": f"{goes['message']} Type {goes['type']} to confirm.", "confirm": goes})


def _save_install(db, s, d, body, request, now):
    """(#1006) A change to an install setting, from either route: refused if the value isn't one it takes (400), nothing
    to do if it holds that one already (and its row reads back, #1735), else the fresh check (403 reauth_required), then saved and logged with the old
    value and the new. now(): the value as a page shows it, for "was" (#923). (#156) A setting of a page of its own
    (settings.OWN_PAGES) is refused first (403, saying where), before its value is checked or anything is logged."""
    if (no := settings.elsewhere(d)):   # (#156) a page's own: never through here, not even a bad value's message
        raise HTTPException(403, no)
    try:
        value = d.clean(body.value)
    except settings.SettingError as e:
        raise HTTPException(400, str(e))
    if value == _held(db, d) and d.key not in settings.unread_rows(db):   # (#1735) a row that doesn't read back is put right
        return
    _confirmed(db, request, s, d, value, body.confirm)   # (#998) said and confirmed first, before the fresh check
    fresh(request, s, "change a server setting")
    with dbm.transaction(db):
        _unchanged(body, now(), d)
        old = _held(db, d)
        settings.put(db, d.key, value, by=s["id"])
        _log(db, s, None, "install", {"setting": d.key, "label": d.label, **_values(d, old, value)}, request)


def _ends_sign_ins(db, before, value, request, s, *, d):
    """(#1001) A shorter sign-in or idle sign-out ends the sign-ins it leaves too old or unused, at their next request:
    while it would end any, it's asked first (_confirmed) with how many, and whether this one is among them. (A reset
    never shortens one: their defaults are their longest.)"""
    n, yours = main.sessions_ended(db, {d.env: value}, s["sid"])
    if not n:
        return None
    return {"count": n, "yours": yours, "title": f"End {n} sign-in{'' if n == 1 else 's'}?",
            "action": "End it" if n == 1 else "End them",
            "message": f"{'1 sign-in is' if n == 1 else f'{n} sign-ins are'} older, or unused for longer, than this change "
                       f"allows: {'it ends' if n == 1 else 'each ends'} at its next request, and its person signs in again."
                       + (" Yours here is one of them: you'll be signed out too." if yours else "")}


for _d in settings.SETTINGS.values():   # (#1001) each sign-in length's change, asked first where it ends sign-ins
    if _d.env in main.SIGN_IN_LENGTHS:
        _d.confirm = functools.partial(_ends_sign_ins, d=_d)


def _reset_install(db, s, defs, request, section=None, label=None, confirm=None):
    """(#1006) Install settings back to their defaults: the fresh check when one has a saved value (403
    reauth_required); logged with what each held and goes back to. Returns the keys that had one. (#156) Refused
    first (403, saying where) when one is a page's own (settings.OWN_PAGES), whatever is saved."""
    for d in defs:   # (#156) a page's own: never through here
        if (no := settings.elsewhere(d)):
            raise HTTPException(403, no)
    have, unread = settings.read_install(db)   # (#1735) a row that doesn't read back is taken away too
    if not any(d.key in have or d.key in unread for d in defs):
        return []
    for d in defs:   # (#998) a default that must be confirmed: asked as a change to it is
        if d.key in have:
            _confirmed(db, request, s, d, d.default, confirm)
    fresh(request, s, "reset a server setting")
    with dbm.transaction(db):
        have = settings.stored(db, "install")
        gone = settings.clear(db, [d.key for d in defs], "install")
        changes = [{"setting": d.key, "label": d.label, **_values(d, have.get(d.key), d.default)} for d in defs if d.key in gone]
        if section and gone:
            _log(db, s, None, "install", {"section": section, "label": label, "settings": gone, "reset": True, "changes": changes}, request)
        elif gone:
            _log(db, s, None, "install", {**changes[0], "reset": True}, request)
    return gone


def _log(db, s, pid, scope, detail, request):
    if scope == "profile":
        activity.log(db, "settings", s, pid, detail, _client_ip(request))
    else:
        activity.log(db, f"settings.{scope}", s, None, detail, _client_ip(request))


@router.get("/api/profiles/{pid}/settings")
def merged(pid: int, s=Depends(user), db=Depends(get_db)):
    """Every setting's value for this person on this profile, nested as settings.json was (what the page reads)."""
    role = need(db, s, pid, "viewer")
    return settings.merged(db, pid, s["id"], accounts.is_admin(db, s), role)


@router.get("/api/profiles/{pid}/settings/sections")
def sections(pid: int, s=Depends(user), db=Depends(get_db)):
    """The Settings screen: each section with its settings, their values, where each value comes from ("default" or
    a scope) and whether this person may change it."""
    role = need(db, s, pid, "viewer")
    is_admin = accounts.is_admin(db, s)
    eff = settings.effective(db, pid, s["id"])
    out = []
    for sid, title, help in settings.SECTIONS:
        items = []
        for k, d in settings.SETTINGS.items():
            if d.section != sid or not d.screen or not settings.shown_to(k, is_admin) or (role == "viewer" and d.readers == "editor"):
                continue   # not d.screen: a page's own (the guide's, #199); not shown_to: an admin's alone (#998); readers: not a viewer's
            v, src = eff[k]
            items.append({**d.public(), "value": v, "from": src, "can_change": settings.may_change(d.scope, role, is_admin)})
        if items:
            out.append({"id": sid, "title": title, "help": help, "settings": items})
    return {"role": role, "sections": out}


class Value(BaseModel):
    value: Any
    # (#923) the value as the page read it, its version: sent with a whole value (a list, a map) that the page made
    # from it, so a change made since, in another tab or by someone else, isn't lost under it
    was: Any = None
    # (#1730) a change sent as the page is left while the one before it is still on its way ("was" that one's value):
    # the value that one was made from. Either may reach the server first; this one first, it's saved (that one's
    # change is in it), and that one, after, is refused as changed since
    was_before: Any = None
    confirm: Any = None   # (#998) what's typed to confirm a change that's asked first (_confirmed)


def _unchanged(body, now, d, shown=None):
    """(#923) Refuse (409) a change sent with the value it was read at ("was") when the setting holds another now: the
    page shows it as it is (it reads it again) and the change is made again on that. Call inside the transaction.
    shown: (#1695) the value as the pages read it (settings.carried_one), which a page's "was" may be instead.
    was_before (#1730): the value the save still on its way was made from, which the setting may hold instead.
    Gives back the value read that the setting holds (now, without a "was")."""
    if "was" not in body.model_fields_set:
        return now
    for read in [body.was] + ([body.was_before] if "was_before" in body.model_fields_set else []):
        if read == now or (shown is not None and read == shown):
            return read
    raise HTTPException(409, f"“{d.label}” was changed since this page read it, in another tab or by someone else. "
                             "It's shown as it is now: make your change again.")


@router.put("/api/profiles/{pid}/settings/{key}")
def change(pid: int, key: str, body: Value, request: Request, s=Depends(user), db=Depends(get_db)):
    role = need(db, s, pid, "viewer")
    try:
        d = settings.get_def(key)
    except settings.SettingError as e:
        raise HTTPException(404, str(e))
    _not_by_profile(d)
    _check(db, s, pid, d, role)
    if d.scope == "install":
        _save_install(db, s, d, body, request, lambda: settings.effective(db, pid, s["id"])[key][0])
        return settings.merged(db, pid, s["id"], accounts.is_admin(db, s), role)
    try:
        with dbm.transaction(db):
            now = settings.effective(db, pid, s["id"])[key][0]
            shown = settings.carried_one(db, pid, key, now)   # (#1695) a setting carried over to a lab, as the pages read it
            read = _unchanged(body, now, d, shown)
            # (#1695) made from the value as read (carried) or as stored: saved as the lab's own either way
            as_read = read == shown and shown != now
            settings.put(db, key, settings.settled(db, pid, key, body.value, as_read), pid=pid, uid=s["id"], by=s["id"])
            _log(db, s, pid, d.scope, {"setting": key, "label": d.label}, request)
    except settings.SettingError as e:
        raise HTTPException(400, str(e))
    return settings.merged(db, pid, s["id"], accounts.is_admin(db, s), role)


class Reset(BaseModel):
    confirm: Any = None   # (#998) as Value's: an install setting's reset that's asked first (_confirmed)


@router.delete("/api/profiles/{pid}/settings/{key}")
def reset_one(pid: int, key: str, request: Request, body: Reset | None = None, s=Depends(user), db=Depends(get_db)):
    """Back to the default (or to the value under it, an install-wide one)."""
    role = need(db, s, pid, "viewer")
    try:
        d = settings.get_def(key)
    except settings.SettingError as e:
        raise HTTPException(404, str(e))
    _not_by_profile(d)
    _check(db, s, pid, d, role)
    if d.scope == "install":
        _reset_install(db, s, [d], request, confirm=body and body.confirm)
        return settings.merged(db, pid, s["id"], accounts.is_admin(db, s), role)
    with dbm.transaction(db):
        if settings.clear(db, [key], d.scope, pid, s["id"]):
            _log(db, s, pid, d.scope, {"setting": key, "label": d.label, "reset": True}, request)
    return settings.merged(db, pid, s["id"], accounts.is_admin(db, s), role)


class Section(BaseModel):
    section: str
    confirm: Any = None   # (#998) as Value's


@router.post("/api/profiles/{pid}/settings/reset")
def reset_section(pid: int, body: Section, request: Request, s=Depends(user), db=Depends(get_db)):
    """Reset to defaults: every setting of the section this person may change. Those they may not (an install
    setting, for someone who isn't an admin) are left as they are and listed in "kept"."""
    role = need(db, s, pid, "viewer")
    titles = {sid: title for sid, title, _ in settings.SECTIONS}
    if body.section not in titles:
        raise HTTPException(404, "There's no such section.")
    is_admin = accounts.is_admin(db, s)
    mine = [d for d in settings.SETTINGS.values() if d.section == body.section and not d.by_profile]
    if not mine:   # (documents 5, #1402) a section of a setting kept by profile alone: changed by its own route
        raise HTTPException(404, "There's no such section.")
    allowed = [d for d in mine if settings.may_change(d.scope, role, is_admin)]
    if not allowed:
        raise HTTPException(403, "You can't change the settings in this section.")
    if any(d.scope == "profile" for d in allowed):   # (as _check: asked again where they're written)
        need(db, s, pid, "editor")
    reset = _reset_install(db, s, [d for d in allowed if d.scope == "install"], request, body.section, titles[body.section], body.confirm)
    with dbm.transaction(db):
        for scope in ("profile", "user"):
            gone = settings.clear(db, [d.key for d in allowed if d.scope == scope], scope, pid, s["id"])
            if gone:
                _log(db, s, pid, scope, {"section": body.section, "label": titles[body.section], "settings": gone, "reset": True}, request)
            reset += gone
    return {"reset": reset, "kept": [d.key for d in mine if d not in allowed], "settings": settings.merged(db, pid, s["id"], is_admin, role)}


# ---------------------------------------------------------------- dashboard presets by condition (#186)

@router.get("/api/profiles/{pid}/condition-presets")
def condition_presets(pid: int, s=Depends(user), db=Depends(get_db)):
    """Settings → Dashboard → Start from a condition (presets.py): the conditions, their labs matched to this
    profile's series, and those its problem list names. Owners and editors, who change the settings they fill in;
    nothing is changed here."""
    need(db, s, pid, "editor")
    return presets.offer(db, pid, s["id"])


# ---------------------------------------------------------------- a person's own settings, without a profile (#42)
# Every page reads these (the time zone and date format), including pages that aren't about one profile (the
# account page) and accounts with no profile yet. The first page loaded after signing in fills those not set yet
# from the browser.

def _user_values(db, uid):
    eff = settings.effective(db, None, uid)
    return {k: v for k, (v, _) in eff.items() if settings.SETTINGS[k].scope == "user" and not settings.SETTINGS[k].by_profile}


@router.get("/api/settings/user")
def user_values(s=Depends(user), db=Depends(get_db)):
    """{key: value} for every per-user setting (flat keys), as this person has them."""
    return _user_values(db, s["id"])


class UserValue(Value):
    # the browser's own, filled in by the first page after signing in (dates.js datesReady): stored only if this
    # person hasn't one yet, and not logged, as they changed nothing (#524: each first sign-in logged "changed their
    # own setting Time zone")
    if_unset: bool = False


@router.put("/api/settings/user/{key}")
def change_user_value(key: str, body: UserValue, request: Request, s=Depends(user), db=Depends(get_db)):
    try:
        d = settings.get_def(key)
    except settings.SettingError as e:
        raise HTTPException(404, str(e))
    _not_by_profile(d)
    if d.scope != "user":
        raise HTTPException(404, "That setting belongs to a profile.")
    try:
        with dbm.transaction(db):
            if body.if_unset:
                d.clean(body.value)   # checked all the same
                if key not in settings.stored(db, "user", uid=s["id"]):
                    settings.put(db, key, body.value, uid=s["id"], by=s["id"])
            else:
                _unchanged(body, settings.effective(db, None, s["id"])[key][0], d)
                settings.put(db, key, body.value, uid=s["id"], by=s["id"])
                _log(db, s, None, "user", {"setting": key, "label": d.label}, request)
    except settings.SettingError as e:
        raise HTTPException(400, str(e))
    return _user_values(db, s["id"])


@router.get("/api/settings/user/sections")
def user_sections(s=Depends(user), db=Depends(get_db)):
    """The Settings screen's sections of this person's own settings (Display: theme, dates, units), as
    /api/profiles/{pid}/settings/sections gives them: for someone with no profile yet (#169)."""
    eff = settings.effective(db, None, s["id"])
    out = []
    for sid, title, help in settings.SECTIONS:
        items = [{**d.public(), "value": eff[k][0], "from": eff[k][1], "can_change": True}
                 for k, d in settings.SETTINGS.items() if d.section == sid and d.scope == "user" and d.screen]
        if items:
            out.append({"id": sid, "title": title, "help": help, "settings": items})
    return {"role": None, "sections": out}


@router.post("/api/settings/user/reset")
def reset_user_section(body: Section, request: Request, s=Depends(user), db=Depends(get_db)):
    """Back to the defaults: every one of this person's own settings in the section."""
    titles = {sid: title for sid, title, _ in settings.SECTIONS}
    keys = [k for k, d in settings.SETTINGS.items() if d.section == body.section and d.scope == "user" and not d.by_profile]
    if not keys:
        raise HTTPException(404, "There's no such section.")
    with dbm.transaction(db):
        gone = settings.clear(db, keys, "user", None, s["id"])
        if gone:
            _log(db, s, None, "user", {"section": body.section, "label": titles[body.section], "settings": gone, "reset": True}, request)
    return {"reset": gone, "settings": _user_values(db, s["id"])}


# ---------------------------------------------------------------- the install's own settings, without a profile (#167)
# The Admin page shows these (connected sources' sync defaults): an admin may have no profile at all. Admins only,
# with their own second factor once the server has more than one account (main.admin).
# A setting that stands for a variable (#999) says which ("env"), and its value is the one in force: "install" or
# "default" (#1158: the environment sets none of them; every one can be changed here).
# "variables": every variable of config.VARS, its value in force, where it comes from and its default, and the
# setting that stands for it, if one does (none of them is a secret); "container": the container's own (RECEIVER_PORT).

def _install_item(d, have):
    if d.env:   # (#1006) "saved": a value saved here that isn't the one in force (left out: SANGUITY_SAVED_SETTINGS=off)
        value, src = settings.in_force(d.key)
        return {**d.public(), "value": value, "from": src, "env": d.env, "can_change": True,
                **({"saved": have[d.key]} if d.key in have and src != "install" else {})}
    return {**d.public(), "value": have.get(d.key, d.default), "from": "install" if d.key in have else "default", "can_change": True}


def _variables():
    out = {}
    for name, v in config.VARS.items():
        src, value = config.lookup(name)
        out[name] = {"value": list(value) if isinstance(value, tuple) else value, "from": src,
                     "default": list(v.default) if isinstance(v.default, tuple) else v.default, "setting": v.setting,
                     **({"container": True} if name in config.CONTAINER else {})}
    return out


def _install_sections(db):
    have = settings.stored(db, "install")
    out = []
    for sid, title, help in settings.SECTIONS:
        if sid in settings.OWN_PAGES:   # (#156) that page has its own (Off-site copies: slice 4)
            continue
        items = [_install_item(d, have) for d in settings.SETTINGS.values() if d.section == sid and d.scope == "install"]
        if items:
            out.append({"id": sid, "title": title, "help": help, "settings": items})
    # settings_at: where this install's environment is set (general.py, by the way it's deployed), named beside each of
    # the container's own (#1119); taken: what the first start of this version took from it, until an admin has seen it
    from . import settings_import
    return {"sections": out, "variables": _variables(), "saved_ignored": config.saved_ignored(),
            "settings_at": general.KINDS[general.deployment()]["settings"], "taken": settings_import.notice(db)}


@router.get("/api/settings/install")
def install_values(s=Depends(admin), db=Depends(get_db)):
    """The install-wide settings in their sections, each with its value and whether it's the default."""
    return _install_sections(db)


@router.put("/api/settings/install/{key}")
def change_install_value(key: str, body: Value, request: Request, s=Depends(admin), db=Depends(get_db)):
    try:
        d = settings.get_def(key)
    except settings.SettingError as e:
        raise HTTPException(404, str(e))
    if d.scope != "install":
        raise HTTPException(404, "That setting isn't one of the server's.")
    _save_install(db, s, d, body, request, lambda: _install_item(d, settings.stored(db, "install"))["value"])
    return _install_sections(db)


@router.post("/api/settings/install/reset")
def reset_install_section(body: Section, request: Request, s=Depends(admin), db=Depends(get_db)):
    """Back to the defaults: every install-wide setting of the section."""
    titles = {sid: title for sid, title, _ in settings.SECTIONS}
    defs = [d for d in settings.SETTINGS.values() if d.section == body.section and d.scope == "install"]
    if not defs:
        raise HTTPException(404, "There's no such section.")
    gone = _reset_install(db, s, defs, request, body.section, titles[body.section], body.confirm)
    return {"reset": gone, **_install_sections(db)}


@router.post("/api/settings/install/taken/seen")
def taken_seen(s=Depends(admin), db=Depends(get_db)):
    """(#1158) General's word on what was taken from the environment has been read: it isn't shown again."""
    from . import settings_import
    with dbm.transaction(db):
        settings_import.seen(db)
    return {"taken": None}


@router.get("/api/settings/install/backups-logging")
def install_backups_logging(s=Depends(admin)):
    """(#1002) Backups' Folder and key, and Logging (General → Backups and Logging before #1153): the backups folder, the key, where the logs are read (general.py)."""
    return general.backups_logging()


@router.get("/api/settings/install/about")
def install_about(s=Depends(admin), db=Depends(get_db)):
    """(#1004) Install → About (General's before #1153): the version, the deployment, the folders, the limits (general.py),
    and whether the install is ready for 0.5.0 (ready.py). Contacts nobody."""
    from . import ready
    return {**general.about(), "ready": ready.words(ready.read(db), counts=True)}


# ---------------------------------------------------------------- (#1159) General → This server

def _instance(db):
    from . import updates
    have = settings.stored(db, "install")
    return {"name": settings.install_value("instance.name") or "", "updates": updates.state(db),
            "oneclick": updater.oneclick(db),   # (#1598) one-click update: whether Update now can run, the latest run
            "defaults": {k: have.get(k, settings.SETTINGS[k].default) for k in settings.NEW_PEOPLE},
            "set": sorted(k for k in settings.NEW_PEOPLE if k in have),
            "date_formats": settings.DATE_FORMATS, "units": settings.UNIT_CHOICES}


@router.get("/api/settings/install/instance")
def instance_state(s=Depends(admin), db=Depends(get_db)):
    """This server's name, the update check and what it last found, and the defaults new people start with."""
    return _instance(db)


@router.put("/api/settings/install/defaults/{key}")
def new_people_default(key: str, body: Value, request: Request, s=Depends(admin), db=Depends(get_db)):
    """A default for new people (a time zone, a date format, the units): the install's own row of that setting of each
    person's, under theirs; null takes it away. The fresh check, then logged."""
    if key not in settings.NEW_PEOPLE:
        raise HTTPException(404, "That isn't one of the defaults for new people.")
    d = settings.get_def(key)
    try:
        value = None if body.value is None or body.value == "" else d.clean(body.value)
    except settings.SettingError as e:
        raise HTTPException(400, str(e))
    have = settings.stored(db, "install")
    if have.get(key) == value or (value is None and key not in have):
        return _instance(db)
    fresh(request, s, "change a server setting")
    with dbm.transaction(db):
        if value is None:
            settings.clear(db, [key], "install")
        else:
            settings.put(db, key, value, scope="install", by=s["id"])
        _log(db, s, None, "install", {"setting": key, "label": f"{d.label}, for new people", "from": have.get(key), "to": value}, request)
    return _instance(db)


@router.post("/api/settings/install/updates/check")
def updates_check_now(s=Depends(admin), db=Depends(get_db)):
    """Check for a new version now (while the check is on): what it found, or why it couldn't."""
    from . import updates
    if not updates.on():
        raise HTTPException(409, "Checking for new versions is off: turn it on first.")
    updates.check(db, s)
    return _instance(db)


class UpdateSeen(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run: str | None = Field(default=None, max_length=40)


@router.post("/api/settings/install/updates/seen")
def updates_seen(body: UpdateSeen | None = None, s=Depends(admin), db=Depends(get_db)):
    """(#1597) "Updated to X.Y.Z" read (nav.js): not said again until a newer version, and (#1598) the shown
    went-back or stuck notice, only when body.run names it and it is still the latest."""
    from . import updater, updates
    with dbm.transaction(db):
        updates.seen(db)
        if body and body.run is not None:
            updater.dismiss(db, body.run)
    return {"updated": None}


# ---------------------------------------------------------------- (#1598) one-click update: an admin asks, the updater acts
# (server/updater.py). Every one an admin's; apply and cancel also the fresh check, after their own checks.

class UpdateTo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(max_length=40)


@router.get("/api/settings/install/updates/oneclick")
def updates_oneclick(s=Depends(admin), db=Depends(get_db)):
    """Whether Update now can run, and if not why; the updater as it last said; the latest run; the freeze."""
    return updater.oneclick(db)


@router.post("/api/settings/install/updates/apply", status_code=202)
def updates_apply(body: UpdateTo, request: Request, s=Depends(admin), db=Depends(get_db)):
    """Update now: to the newer release the check found (the body only confirms which). 409 with words while it
    can't; 400 for another version; 403 reauth_required."""
    try:
        return {"run": updater.apply(db, body.version, s, _client_ip(request),
                                     confirm=lambda: fresh(request, s, "update Sanguity"))}
    except updater.Refused as e:
        raise HTTPException(e.status, str(e)) from None


@router.post("/api/settings/install/updates/cancel")
def updates_cancel(request: Request, s=Depends(admin), db=Depends(get_db)):
    """Cancel the update under way, before the runner applies it: 409 with words once it can't; 403 reauth_required."""
    try:
        return updater.cancel(db, s, _client_ip(request), confirm=lambda: fresh(request, s, "cancel an update"))
    except updater.Refused as e:
        raise HTTPException(e.status, str(e)) from None


@router.get("/api/settings/install/updates/run")
def updates_run(s=Depends(admin), db=Depends(get_db)):
    """The run as it is (a poll moves it on: updater.step)."""
    updater.step(db)
    return updater.run_state(db)


# ---------------------------------------------------------------- the settings that need a restart (#1121, server_settings.py),
# each in its section of Settings → Install (#1173, www/js/restart.js)

CS_SECTIONS = ("sec-sync", "directory")   # (#1096) connected sources' cards, shown only while they're on

class RestartValues(BaseModel):
    values: dict[str, Any]
    confirm: Any = None   # (#1131's review) trusting every address's forwarded headers is typed to confirm


TRUST_ALL = "trust everyone"   # typed to confirm the trusted proxies "*" (or 0.0.0.0/0, ::/0)


def _proxies_guard(request, value, typed):
    """(#1131's review) The trusted proxies a change would put in force (value: as proxies() gives it). A list that leaves
    out the proxy this request came through is refused: after a restart the server would take that proxy's address for
    every visitor's, and might no longer see HTTPS. Trusting everyone ("*") is asked first (_confirmed's 409), since any
    client that can reach the app could then claim any address."""
    peer = request.scope.get("sanguity.peer")   # the address it came through, before the forwarded headers (PeerKept)
    if peer and (peer != (request.client.host if request.client else None) or "x-forwarded-for" in request.headers) \
            and not server_settings.proxies_cover(value, peer):
        raise HTTPException(409, f"Not saved: this page reached the server through a proxy at {peer}, which that list leaves "
                                 "out. After a restart the server would take the proxy's address for every visitor's (sign-in "
                                 f"limits, the activity log) and might not see HTTPS. Add {peer} to the list.")
    d = server_settings.DEFS["FORWARDED_ALLOW_IPS"]
    if value == "*" and server_settings.next_values().get(d.name, d.default) != "*" and _said(typed) != _said(TRUST_ALL):
        goes = {"count": 1, "type": TRUST_ALL, "title": "Trust every address's forwarded headers?", "action": "Trust everyone",
                "message": "With * (or 0.0.0.0/0, ::/0), any client that can reach the app can claim to be any address and to "
                           "have come over HTTPS: sign-in limits, the activity log and the Secure cookie would believe it. "
                           "Only where nothing but your own proxy can reach the app (as in Sanguity's Docker templates)."}
        raise HTTPException(409, {"code": "confirm", "message": f"{goes['message']} Type {TRUST_ALL} to confirm.", "confirm": goes})


CHANGE_IT = "change it"   # (#1159) typed to confirm a URL base, built-in HTTPS or an outbound proxy, or the sharing port (#1339)
RISKY_SAYS = {
    "Address": "After the restart Sanguity answers at the new URL base only: your reverse proxy must forward it, or "
               "nobody reaches the app.",
    "Built-in HTTPS": "After the restart Sanguity also serves HTTPS on its own port with this certificate.",
    "Outbound proxy": "After the restart every outside connection goes through this proxy: a sign-in with the sign-in "
                      "provider, Health Links and notifications stop working while it can't be reached.",
    "Sharing port": "After the restart the sharing port answers anyone who can reach it, for share links and calendar feeds "
                    "marked for the internet and nothing else.",
}

HSTS_SAYS = ("After the restart its HTTPS port sends HSTS: a browser that visits it then uses only HTTPS for this host "
             "name for a year, so the plain-http port on that name stops working there, and turning HSTS off later "
             "doesn't undo that.")


def _next_with(values):
    nxt = dict(server_settings.next_values())
    for name, v in values.items():
        d = server_settings.DEFS[name]
        nxt[name] = d.default if v is None or v == "" else d.check(v)
    return nxt


def _https_check(values):
    """(#1159) Built-in HTTPS's certificate and key, checked as the server will load them, before they're saved."""
    if not {"HTTPS_CERT", "HTTPS_KEY"} & set(values):
        return
    nxt = _next_with(values)
    if bool(nxt.get("HTTPS_CERT")) != bool(nxt.get("HTTPS_KEY")):
        raise HTTPException(400, "Built-in HTTPS needs both its certificate file and its key file (or neither, to turn it off).")
    if (files := server_settings.https_files(nxt)):
        try:
            server_settings.certificate(*files)
        except server_settings.Refused as e:
            raise HTTPException(400, f"Not saved: {e}")


def _sharing_check(values):
    """(#1339) The sharing port's rules between settings (server_settings.sharing_check), before the question."""
    try:
        server_settings.sharing_check(_next_with(values), values)
    except server_settings.Refused as e:
        raise HTTPException(400, str(e))


def _risky_guard(values, typed):
    """(#1159) A change to the URL base, built-in HTTPS or the outbound proxy can cut people off, and the sharing port
    (#1339) opens a port anyone can reach: asked first, as trusting everyone is (_confirmed's 409). Tried at the next
    start and kept once healthy; manage.py config reset puts one back from the command line."""
    nxt, before = _next_with(values), server_settings.next_values()
    changed = {k for k, d in server_settings.DEFS.items()
               if before.get(k, d.default) != nxt.get(k, d.default) and nxt.get(k, d.default) != d.default}
    groups = [g for g in server_settings.RISKY if any(server_settings.DEFS[k].group == g for k in changed)]
    if groups and _said(typed) != _said(CHANGE_IT):
        hsts = "HTTPS_HSTS" in changed   # (#1177) turned on: said as it is, and named for the reset
        says = [RISKY_SAYS[g] for g in groups
                if g != "Built-in HTTPS" or any(server_settings.DEFS[k].group == g for k in changed - {"HTTPS_HSTS"})]
        names = ", ".join([server_settings.RISKY[g] for g in groups] + (["HTTPS_HSTS"] if hsts else []))
        goes = {"count": 1, "type": CHANGE_IT, "title": "Change how the server is reached?", "action": "Save",
                "message": " ".join(says + ([HSTS_SAYS] if hsts else [])) + " If it doesn't come up healthy it goes back to the "
                           "settings before by itself; if it does but locks you out, python -m server.manage config reset "
                           f"{names} puts it back."}
        raise HTTPException(409, {"code": "confirm", "message": f"{goes['message']} Type {CHANGE_IT} to confirm.", "confirm": goes})


def _https_state():
    """(#1159) Built-in HTTPS's certificate as the next start loads it: its names and expiry, warned 30 days before."""
    files = server_settings.https_files(server_settings.next_values())
    if not files:
        return None
    try:
        return server_settings.certificate(*files)
    except server_settings.Refused as e:
        return {"problem": str(e)}


def _sharing_state():
    """(#1339) What the sharing port's settings for the next start leave to put right: {"warn"}, or None."""
    warn = server_settings.sharing_warning(server_settings.next_values())
    return {"warn": warn} if warn else None


def _restart_state():
    from . import outside
    st = server_settings.state()
    st["https"] = _https_state()
    st["sharing"] = _sharing_state()
    st["sharing_open"] = server_settings.sharing_state()   # (#1339, sharing-port 5) the address in force, for General's Check now
    nxt = server_settings.next_values().get("OUTBOUND_PROXY", "")   # (#1159) its password: write-only, or the environment's
    st["proxy_password"] = {"source": outside.proxy_password_source(address=nxt),
                            "env": config.managed_by(outside.PROXY_PASSWORD_ENV) or outside.PROXY_PASSWORD_ENV,
                            "elsewhere": outside.proxy_password_elsewhere(nxt)}   # (#1553) the environment's, kept for another
    if not settings.connected_sources():   # (#1096) none of theirs while they're off, as About's limits
        st["settings"] = [r for r in st["settings"] if r["section"] not in CS_SECTIONS]
    kind = general.deployment()
    # (#1131's review) Restart now's question: it starts again only where something restarts it
    says = ("Sanguity stops, and starts again only because its container restarts it automatically (" +
            general.KINDS[kind]["name"] + ": Sanguity's template restarts it unless stopped)." if kind != "other" else
            "Sanguity stops. This server wasn't started by one of Sanguity's templates (SANGUITY_DEPLOYMENT isn't set), so "
            "nothing is known to start it again: unless its container or service restarts it automatically, it stays "
            "stopped until you start it yourself.")
    return {**st, "settings_at": general.KINDS[kind]["settings"], "deployment": kind, "restart_says": says}


def _restart_label(name):
    d = server_settings.DEFS[name]
    return f"{d.label} ({d.group})"


@router.get("/api/settings/install/restart")
def restart_state(s=Depends(admin)):
    """The settings that need a restart: each one's value in force and where it's from, the value the next start takes
    where it differs, and whether a restart is waited for, or the last start fell back to the values before."""
    return _restart_state()


def _file_bytes(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def _put_file_back(path, data):
    """The file as it was (data; None: there was none), written under a fresh name and renamed over it."""
    try:
        if data is None:
            if os.path.lexists(path):
                os.remove(path)
            return
        tmp = f"{path}.back-{secrets.token_hex(4)}"
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:   # (the app's alone, as the file is)
            f.write(data)
        os.replace(tmp, path)
    except OSError:
        log.warning("%s couldn't be put back as it was", path)


@router.put("/api/settings/install/restart/values")
def restart_values(body: RestartValues, request: Request, s=Depends(admin), db=Depends(get_db)):
    """Save values ({name: value, or null for the default}) for the next start: each checked against its bounds
    (400); the fresh check (403 reauth_required), then logged with its old and
    new value. Nothing changes in the running server: Install's bar says what waits for a restart."""
    for name, v in body.values.items():   # every value checked before the fresh check, as an install setting's
        d = server_settings.DEFS.get(name)
        if d is None:
            raise HTTPException(404, f"There's no setting called {name} here.")
        try:
            v = d.default if v is None or v == "" else d.check(v)
        except server_settings.Refused as e:
            raise HTTPException(400, str(e))
        if name == "FORWARDED_ALLOW_IPS":
            _proxies_guard(request, v, body.confirm)
    _https_check(body.values)
    _sharing_check(body.values)
    _risky_guard(body.values, body.confirm)
    fresh(request, s, "change a server setting")
    if "OUTBOUND_PROXY" in body.values:
        from . import outside
        outside.keep_env_password(db)
    earlier = wrote = None
    try:
        with dbm.transaction(db):   # the admin asked again before the file is written, and its log with it
            earlier = _file_bytes(server_settings.path())   # (under the lock: another's change saved while this waited is in it)
            try:
                changed = server_settings.change(body.values, by=s["username"])
            except server_settings.Refused as e:
                raise HTTPException(400, str(e))
            except LookupError as e:
                raise HTTPException(409, str(e))
            except OSError as e:
                raise HTTPException(500, f"Not saved: {server_settings.path()} couldn't be written ({type(e).__name__}).")
            wrote = _file_bytes(server_settings.path()) if changed else None
            for name, old, new in changed:
                _log(db, s, None, "install", {"setting": name, "label": _restart_label(name) + ", at the next restart",
                                              "from": old, "to": new}, request)
    except BaseException:   # the log or the commit failed: the file is as it was, so what is kept is what was logged
        if wrote is not None and _file_bytes(server_settings.path()) == wrote:   # (only what this request wrote)
            _put_file_back(server_settings.path(), earlier)
        raise
    return _restart_state()


@router.post("/api/settings/install/restart")
def restart_now(request: Request, s=Depends(admin), db=Depends(get_db)):
    """Restart now: after the fresh check, logged with what it puts in force, the receiver's settings are copied for it
    (it restarts itself on seeing them change), and the app stops once this has been answered; Docker's restart policy
    starts it again, and the next start tries what's pending (server_settings.start)."""
    if server_settings.state()["trying"]:   # a stop now would be taken for theirs failing: the next start would drop them
        raise HTTPException(409, f"The settings this server started with are still being checked (it takes about "
                                 f"{server_settings.PROMOTE_SECONDS} seconds after a start): restart once they're kept.")
    if (err := server_settings.read_doc()[1]):   # (#1713) it wouldn't start again: say so now, while it still runs
        raise HTTPException(409, f"Not restarted: {err}, and the server won't start without it. Make it readable again "
                                 "(or restore it from a backup) first.")
    fresh(request, s, "restart the server")
    now, nxt = server_settings.in_force(), server_settings.next_values()
    changes = [{"setting": n, "label": _restart_label(n), "from": now.get(n, d.default), "to": nxt.get(n, d.default)}
               for n, d in server_settings.DEFS.items() if now.get(n, d.default) != nxt.get(n, d.default)]
    with dbm.transaction(db):
        activity.log(db, "server.restart", s, None, {"changes": changes}, _client_ip(request))
    server_settings.write_receiver(nxt)
    server_settings.stop_soon()
    return {"restarting": True, "changes": changes}


class Rename(BaseModel):
    name: str
    to: Any = None


@router.put("/api/profiles/{pid}/settings/{key}/name")
def rename(pid: int, key: str, body: Rename, request: Request, s=Depends(user), db=Depends(get_db)):
    """One name of a name map, changed where it's shown (#38): {"name", "to"}; no "to" shows the name as it is again.
    Returns the merged settings, like a change."""
    role = need(db, s, pid, "viewer")
    try:
        d = settings.get_def(key)
    except settings.SettingError as e:
        raise HTTPException(404, str(e))
    _not_by_profile(d)
    _check(db, s, pid, d, role)
    try:
        with dbm.transaction(db):
            settings.rename(db, key, body.name, body.to, pid=pid, uid=s["id"], by=s["id"])
            _log(db, s, pid, d.scope, {"setting": key, "label": d.label}, request)
    except settings.SettingError as e:
        raise HTTPException(400, str(e))
    return settings.merged(db, pid, s["id"], accounts.is_admin(db, s), role)
