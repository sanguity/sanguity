"""Saved views of the Documents tab (documents 5, #1402; design §5.8). Each account's own, on each profile: the
user-scope setting documents.views ({profile uid: [view]}, sealed; settings.py by_profile), read by a page as this
profile's list alone (settings.of_profile, in GET …/settings) and written only by PUT /api/profiles/{pid}/doc-views
(routes_doccat.py). A view is {name, filters, q, sort, pin}: what the Documents tab shows (documents.js docState) under
a name; pinned, a card of its five newest documents on the Overview (doc-views.js). Nothing here reads the records or a
document, and nothing of a view is logged."""
import json, re

from . import config
from .documents import KINDS

KEY, LABEL = "documents.views", "Saved document views"
VIEWS_MOST, PINNED_MOST, NAME_MOST, Q_MOST, VALUES_MOST, VALUE_MOST = 20, 3, 60, 200, 50, 200
LIST_MOST = 32_000      # a profile's views as JSON, in characters (one row holds every profile's: kept small)
PROFILES_MOST = 500     # entries in the whole map: household.left's cap on profiles
SORTS = ("new", "old", "title")
LISTS = ("kind", "tag", "from", "year", "source", "linked")
FIELDS = {"name", "filters", "q", "sort", "pin"}

NOT_A_LIST = "Saved views are a list."
NOT_A_VIEW = "A saved view has a name, filters, a search, a sort and whether it's pinned."
NO_NAME = "A saved view's name must be some text."
NAME_LONG = f"A saved view's name is too long (at most {NAME_MOST} characters)."
TWICE = "There's more than one saved view called “{name}”."
TOO_MANY = f"At most {VIEWS_MOST} saved views on a profile."
Q_LONG = f"A saved view's search is text of at most {Q_MOST} characters."
FILTERS = "A saved view's filters aren't ones the Documents page has."
VALUES = f"A saved view has at most {VALUES_MOST} of each filter."
SORT = "A saved view is sorted newest first, oldest first or by title."
PIN = "Pinned is yes or no."
PINNED = f"At most {PINNED_MOST} saved views are pinned to the Overview."
LIST_LONG = f"Saved views on a profile are at most {LIST_MOST:,} characters in all: delete one first."
MAP = "Saved views are kept by profile."
CHANGED = ("Your saved views were changed in another tab since this page read them. They're shown as they are now: "
           "make your change again.")


class ViewError(ValueError):
    """A view refused, said in plain words."""


class Changed(Exception):
    """(409) The views were changed since the page read them."""


def _value(k, x):
    if k == "kind":
        return isinstance(x, str) and x in KINDS
    if k == "tag":
        return isinstance(x, int) and not isinstance(x, bool) and 1 <= x <= 2 ** 53
    if k == "year":   # as the page writes a document's year (String(getFullYear())): an imported date's year 26 or 12026 too
        return isinstance(x, str) and re.fullmatch(r"-?[0-9]{1,6}", x) is not None
    if k == "linked":
        return x == "none"
    return isinstance(x, str) and 0 < len(x) <= VALUE_MOST   # from, source: as the page shows them


def _filters(f):
    if not isinstance(f, dict) or set(f) - {"view", "key", *LISTS}:
        raise ViewError(FILTERS)
    out = {}
    if "view" in f:
        if f["view"] not in ("all", "inbox"):
            raise ViewError(FILTERS)
        if f["view"] == "inbox":
            out["view"] = "inbox"
    for k in LISTS:
        if k not in f:
            continue
        if not isinstance(f[k], list):
            raise ViewError(FILTERS)
        if len(f[k]) > VALUES_MOST:
            raise ViewError(VALUES)
        kept = []
        for x in f[k]:
            if not _value(k, x):
                raise ViewError(FILTERS)
            if x not in kept:
                kept.append(x)
        if kept:
            out[k] = kept
    if "key" in f:
        if not isinstance(f["key"], bool):
            raise ViewError(FILTERS)
        if f["key"]:
            out["key"] = True
    return out


def check(views):
    """A profile's views cleaned (the name's spaces folded, the search trimmed, a filter's values each once, what's
    not set left out), or ViewError in words."""
    if not isinstance(views, list):
        raise ViewError(NOT_A_LIST)
    if len(views) > VIEWS_MOST:
        raise ViewError(TOO_MANY)
    out, names = [], set()
    for v in views:
        if not isinstance(v, dict) or set(v) - FIELDS:
            raise ViewError(NOT_A_VIEW)
        name = " ".join(v["name"].split()) if isinstance(v.get("name"), str) else ""
        if not name:
            raise ViewError(NO_NAME)
        if len(name) > NAME_MOST:
            raise ViewError(NAME_LONG)
        if name.casefold() in names:
            raise ViewError(TWICE.format(name=name))
        names.add(name.casefold())
        q = v.get("q", "")
        if not isinstance(q, str) or len(q.strip()) > Q_MOST:
            raise ViewError(Q_LONG)
        sort = v.get("sort", "new")
        if not isinstance(sort, str) or sort not in SORTS:
            raise ViewError(SORT)
        if not isinstance(v.get("pin", False), bool):
            raise ViewError(PIN)
        out.append({"name": name, "filters": _filters(v.get("filters", {})), "q": q.strip(), "sort": sort,
                    "pin": v.get("pin", False)})
    if sum(v["pin"] for v in out) > PINNED_MOST:
        raise ViewError(PINNED)
    if len(json.dumps(out, separators=(",", ":"), ensure_ascii=False)) > LIST_MOST:
        raise ViewError(LIST_LONG)
    return out


def check_map(whole):
    """The setting's whole value, {profile uid: views}, each list checked (settings.put cleans it with this)."""
    if not isinstance(whole, dict) or len(whole) > PROFILES_MOST or not all(isinstance(k, str) and 0 < len(k) <= 64 for k in whole):
        raise ViewError(MAP)
    return {k: check(v) for k, v in whole.items()}


def _has(db, uid):
    """The uids of the profiles account uid is a member of: on a phone every one there is, as a membership may be lost
    (main.role_of)."""
    if config.PHONE:
        return {r["uid"] for r in db.execute("SELECT uid FROM profiles NOT INDEXED")}
    return {r["uid"] for r in db.execute("SELECT p.uid FROM memberships m JOIN profiles p ON p.id = m.profile_id WHERE m.user_id=?", (uid,))}


def save(db, pid, uid, views, was=None, has_was=False):
    """In the caller's transaction: account uid's saved views on profile pid made exactly views (checked; [] takes the
    profile's entry away), refused (Changed) when has_was and its views now aren't was. Entries of profiles the account
    isn't a member of any more (deleted, or its access ended) are dropped as it's written (design §5.8); nothing is
    written when nothing would change. -> (views, whether this profile's changed)"""
    from . import settings
    views = check(views)
    me = db.execute("SELECT uid FROM profiles WHERE id=?", (pid,)).fetchone()["uid"]   # (the route's need() found it)
    have = settings.whole_of(db, KEY, uid)
    if has_was and was != have.get(me, []):
        raise Changed(CHANGED)
    on = _has(db, uid)
    keep = {k: v for k, v in have.items() if k in on and k != me}
    if views:
        keep[me] = views
    if keep != have:
        if keep:
            settings.put(db, KEY, keep, uid=uid, by=uid)
        else:
            settings.clear(db, [KEY], "user", uid=uid)
    return views, views != have.get(me, [])


def drop_without_access(db, removed=None):
    """In the caller's transaction: every account's saved views of a profile it isn't a member of any more (deleted, or its
    access ended) taken away, the account's row too when none are left (accounts.end_lost_access; profiles.delete_profile).
    Returns how many entries went. On a phone whose database may lack a membership (phone.may_clear) only those of removed go,
    the uid of the profile being deleted."""
    from . import phone, settings
    may, gone = phone.may_clear(), 0
    for r in db.execute("SELECT user_id FROM settings WHERE key=? AND profile_id IS NULL AND user_id IS NOT NULL", (KEY,)).fetchall():
        uid = r["user_id"]
        have = settings.whole_of(db, KEY, uid)
        on = _has(db, uid)
        keep = {k: v for k, v in have.items() if (k in on if may else k != removed)}
        if keep == have:
            continue
        gone += len(have) - len(keep)
        if keep:
            settings.put(db, KEY, keep, uid=uid, by=uid)
        else:
            settings.clear(db, [KEY], "user", uid=uid)
    return gone
