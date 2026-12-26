"""What each API route and page does in a mode other than the normal app's (#1176, docs/superpowers/specs/2026-12-11-demo-mode-design.md §5.3).

A mode is how this server is being run for the request: "demo" (SANGUITY_DEMO=1, the public demo: the app read-only on
fictional records only), "sharing" (a request that came in on the sharing-only port, #1339: share links and calendar
feeds only), "phone" (SANGUITY_PHONE=1, the engine inside the phone app, phone.py: a request from code in the same
process), and "updating" (#1598: while an update's freeze is on, updater.py). Each mode has a table giving API
routes, as (method, path template), one verdict:

- ALLOW: the request goes through as usual (a read a viewer can make);
- PREVIEW: it goes through, as it renders without saving (a summary's or a card's preview, a PDF, a search);
- READ_ONLY: refused with 403 {"detail": READ_ONLY_SAID, "code": READ_ONLY_CODE}, a write a viewer could make;
- HIDDEN: answered 404 {"detail": NOT_FOUND_SAID}, as if there were no such route (admin, editor and owner routes,
  sign-in and setup, outside contact).

It fails closed: a route missing from a mode's table gets the mode's `absent` verdict (in demo mode HIDDEN for GET and
HEAD, READ_ONLY otherwise; in sharing and phone mode HIDDEN for every method), a request no API route matches is HIDDEN, and an
unknown mode HIDDEN for everything. tests/test_demo_mode.py fails until every route has an entry in DEMO, so there
`absent` is only the last line of defence; SHARING lists only its ALLOW routes, so there `absent` is the rule
(tests/test_sharing_port.py). In sharing mode every refusal is the share route's bare 404 (routes_share_links._bare()),
so a refused route can't be told from a wrong token.

The mode comes from mode_of: the listener mark (scope[LISTENER], set only by the port the request came in on, never
read from a header) always wins, then demo mode, then an update's freeze. In phone mode a request without a mark is
in PHONE_REFUSED, a mode with no table, and so is one with the phone mark outside phone mode. Extension rule: a later mode adds itself to
MODES with its own Mode, and one check appended to mode_of after the others; "updating" (#1598) has an absent of
ALLOW for GET/HEAD and READ_ONLY otherwise, an answer giving 503 with Retry-After: 60, and every page served.
"""
import dataclasses, enum
from typing import Callable, Mapping, Optional

from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from starlette.responses import Response
from starlette.routing import Match

from . import config, updater


class Verdict(enum.Enum):
    ALLOW = "allow"
    PREVIEW = "preview"
    READ_ONLY = "read_only"
    HIDDEN = "hidden"


ALLOW, PREVIEW, READ_ONLY, HIDDEN = Verdict.ALLOW, Verdict.PREVIEW, Verdict.READ_ONLY, Verdict.HIDDEN

Route = tuple[str, str]   # (method, path template), the keys of tests/test_security_refresh.py ROUTES

READ_ONLY_SAID = "This is a read-only demo: nothing you change is saved."
READ_ONLY_CODE = "demo_read_only"
NOT_FOUND_SAID = "Not found."


@dataclasses.dataclass(frozen=True)
class Mode:
    table: Mapping[Route, Verdict]
    absent: Callable[[str], Verdict]                  # the verdict for a route not in table, by method
    answer: Callable[[Verdict], Optional[Response]]  # None lets the request through; else the refusal to send
    pages: frozenset[str] = frozenset()              # www-relative files served in this mode ("index.html")
    dirs: tuple[str, ...] = ()                       # www-relative folders served whole ("css/")


# ---------------------------------------------------------------- the demo's verdicts, route by route
# Every route of tests/test_security_refresh.py ROUTES, in its order and grouping, written out, HIDDEN ones too: deny by
# default is the test's job, this table is the review's. The visitor is a viewer of the fictional profiles: what a
# viewer reads is ALLOW, a write a viewer could make READ_ONLY, and the rest HIDDEN.
DEMO: dict[Route, Verdict] = {
    # sign-in and setup: the demo signs its visitor in itself, so no page signs in, sets up or signs in again; signing
    # out is allowed (the visitor's own session)
    ("GET", "/api/setup"): HIDDEN, ("POST", "/api/setup"): HIDDEN,
    ("POST", "/api/login"): HIDDEN, ("POST", "/api/login/code"): HIDDEN,
    ("POST", "/api/login/passkey/options"): HIDDEN, ("POST", "/api/login/passkey"): HIDDEN,
    ("POST", "/api/logout"): ALLOW, ("GET", "/api/healthz"): ALLOW,
    # share link and feed: a token holder's, never a demo visitor's
    ("POST", "/api/share/view"): HIDDEN,
    ("GET", "/api/profiles/{pid}/calendar.ics"): HIDDEN,
    # the account: reading it is allowed; changing the password or proving it's you again is a write a viewer could
    # make (READ_ONLY); sessions, second factors and passkeys are account security, HIDDEN
    ("GET", "/api/me"): ALLOW, ("POST", "/api/me/password"): READ_ONLY,
    ("GET", "/api/sessions"): HIDDEN, ("DELETE", "/api/sessions/{sid}"): HIDDEN,
    ("POST", "/api/sessions/revoke-others"): HIDDEN,
    ("GET", "/api/me/2fa"): HIDDEN, ("POST", "/api/me/2fa/start"): HIDDEN,
    ("POST", "/api/me/2fa/confirm"): HIDDEN, ("POST", "/api/me/2fa/recovery-codes"): HIDDEN,
    ("POST", "/api/me/2fa/off"): HIDDEN, ("GET", "/api/me/passkeys"): HIDDEN,
    ("POST", "/api/me/passkeys/options"): HIDDEN, ("POST", "/api/me/passkeys"): HIDDEN,
    ("PATCH", "/api/me/passkeys/{pk}"): HIDDEN, ("DELETE", "/api/me/passkeys/{pk}"): HIDDEN,
    ("POST", "/api/me/reauth"): READ_ONLY, ("POST", "/api/me/reauth/passkey/options"): READ_ONLY,
    ("POST", "/api/me/reauth/passkey"): READ_ONLY,
    # sign in with OIDC (#1109): sign-in and account security, and the provider's settings an admin's: HIDDEN
    ("GET", "/api/login/oidc"): HIDDEN, ("POST", "/api/login/oidc/start"): HIDDEN,
    ("POST", "/api/login/oidc/return"): HIDDEN,
    ("GET", "/api/me/oidc"): HIDDEN, ("POST", "/api/me/oidc/start"): HIDDEN,
    ("DELETE", "/api/me/oidc/{iid}"): HIDDEN, ("POST", "/api/me/reauth/oidc/start"): HIDDEN,
    ("GET", "/api/settings/install/oidc"): HIDDEN, ("PUT", "/api/settings/install/oidc"): HIDDEN,
    ("POST", "/api/settings/install/oidc/test"): HIDDEN,
    ("POST", "/api/users/{uid}/oidc"): HIDDEN, ("DELETE", "/api/users/{uid}/oidc/{iid}"): HIDDEN,
    # notifications (#1130): they would contact an outside server, and the install's are an admin's: HIDDEN
    ("GET", "/api/settings/install/notify"): HIDDEN, ("PUT", "/api/settings/install/notify/token"): HIDDEN,
    ("POST", "/api/settings/install/notify/test"): HIDDEN,
    ("GET", "/api/me/notify"): HIDDEN, ("PUT", "/api/me/notify"): HIDDEN,
    ("POST", "/api/me/notify/topic"): HIDDEN, ("POST", "/api/me/notify/test"): HIDDEN,
    ("DELETE", "/api/me/notify/renewed"): HIDDEN,
    # anyone signed in: the app's own tables and one's own settings, read (ALLOW); a new profile or a settings change
    # READ_ONLY; upload limits and the lab spreadsheet template (no uploads here, #1383), outside contact and the
    # directory, and a connected source's return (an editor's) HIDDEN
    ("POST", "/api/profiles"): READ_ONLY, ("GET", "/api/uploads/limits"): HIDDEN, ("GET", "/api/lab-names"): ALLOW,
    ("GET", "/api/import/templates/lab-results.csv"): HIDDEN,
    ("GET", "/api/lab-test-pages"): ALLOW, ("GET", "/api/diagnostic"): ALLOW,   # (#1118) the report: a read, nothing kept
    ("GET", "/api/explanations"): ALLOW,   # (#1520) the app's own text, the same for everyone
    ("GET", "/api/household"): ALLOW,   # (#1669) Household: the demo profile's today, read-only as every page
    ("GET", "/api/settings/user"): ALLOW, ("PUT", "/api/settings/user/{key}"): READ_ONLY,
    ("GET", "/api/settings/user/sections"): ALLOW, ("POST", "/api/settings/user/reset"): READ_ONLY,
    ("GET", "/api/directory"): HIDDEN, ("GET", "/api/directory/entry"): HIDDEN,
    ("GET", "/api/outside"): HIDDEN,
    ("POST", "/api/connect/return"): HIDDEN,
    # a profile's, for its viewers: every read is ALLOW; a viewer's own settings, calendar feed and leaving
    # READ_ONLY; renders that save nothing PREVIEW; Start from a condition, connected sources, the emergency card's
    # and key documents' changes (an editor's) HIDDEN
    ("GET", "/api/profiles/{pid}/data"): ALLOW, ("GET", "/api/profiles/{pid}/watch"): ALLOW,
    ("GET", "/api/profiles/{pid}/details"): ALLOW,
    ("GET", "/api/profiles/{pid}/visit-workouts"): ALLOW,
    ("GET", "/api/profiles/{pid}/watch/ecg/{name}"): ALLOW,
    ("GET", "/api/profiles/{pid}/documents"): ALLOW,   # the Documents tab's list (documents 1)
    ("GET", "/api/profiles/{pid}/documents/{doc}"): ALLOW,
    ("HEAD", "/api/profiles/{pid}/documents/{doc}"): ALLOW,
    ("GET", "/api/profiles/{pid}/documents/{doc}/{part:path}"): ALLOW,
    ("GET", "/api/profiles/{pid}/members"): ALLOW, ("GET", "/api/profiles/{pid}/imports"): ALLOW,
    ("GET", "/api/profiles/{pid}/settings"): ALLOW, ("GET", "/api/profiles/{pid}/settings/sections"): ALLOW,
    ("PUT", "/api/profiles/{pid}/settings/{key}"): READ_ONLY,
    ("DELETE", "/api/profiles/{pid}/settings/{key}"): READ_ONLY,
    ("POST", "/api/profiles/{pid}/settings/reset"): READ_ONLY,
    ("PUT", "/api/profiles/{pid}/settings/{key}/name"): READ_ONLY,
    ("GET", "/api/profiles/{pid}/condition-presets"): HIDDEN,
    ("GET", "/api/profiles/{pid}/connections"): HIDDEN, ("GET", "/api/profiles/{pid}/connections/warnings"): HIDDEN,
    ("GET", "/api/profiles/{pid}/calendar"): ALLOW, ("POST", "/api/profiles/{pid}/calendar"): READ_ONLY,
    ("POST", "/api/profiles/{pid}/calendar/rotate"): READ_ONLY, ("PATCH", "/api/profiles/{pid}/calendar"): READ_ONLY,
    ("DELETE", "/api/profiles/{pid}/calendar"): READ_ONLY,
    ("DELETE", "/api/profiles/{pid}/calendar/{feed_id}"): READ_ONLY,
    ("GET", "/api/profiles/{pid}/journal"): ALLOW,
    ("GET", "/api/profiles/{pid}/journal/photos/{photo_id}"): ALLOW,

    ("GET", "/api/profiles/{pid}/medications/reminders"): ALLOW,
    ("GET", "/api/profiles/{pid}/medications/doses"): ALLOW,
    ("GET", "/api/profiles/{pid}/insurance"): ALLOW, ("GET", "/api/profiles/{pid}/insurance/{iid}/{side}"): ALLOW,
    ("GET", "/api/profiles/{pid}/medications/entries"): ALLOW,
    ("GET", "/api/profiles/{pid}/medications/supply"): ALLOW,   # refill running low (#1667, refill 4): each current medication's count
    ("GET", "/api/profiles/{pid}/person"): ALLOW,
    ("GET", "/api/profiles/{pid}/summary"): ALLOW,
    ("GET", "/api/profiles/{pid}/prep"): ALLOW, ("POST", "/api/profiles/{pid}/prep"): READ_ONLY,   # visit prep (#1668): a viewer's read, and a prep row a viewer may make
    ("GET", "/api/profiles/{pid}/prep/{prep_id}/candidates"): ALLOW,   # what may be pulled in since the last visit: a viewer's read (visit-prep 6)
    ("GET", "/api/profiles/{pid}/prep/{prep_id}/match"): ALLOW,   # the visits a past appointment may have been: a viewer's read (visit-prep 7)
    ("POST", "/api/profiles/{pid}/prep/{prep_id}/items"): READ_ONLY, ("PUT", "/api/profiles/{pid}/prep/{prep_id}/items/{iid}"): READ_ONLY, ("DELETE", "/api/profiles/{pid}/prep/{prep_id}/items/{iid}"): READ_ONLY,   # a viewer's own items
    ("POST", "/api/profiles/{pid}/prep/{prep_id}/carry"): READ_ONLY,   # carry: a viewer's own items too (visit-prep 7)
    ("POST", "/api/profiles/{pid}/summary/preview"): PREVIEW, ("POST", "/api/profiles/{pid}/summary/pdf"): PREVIEW, ("POST", "/api/profiles/{pid}/summary/lab-day"): PREVIEW,
    ("GET", "/api/profiles/{pid}/emergency"): ALLOW, ("POST", "/api/profiles/{pid}/emergency/pdf"): PREVIEW,
    ("POST", "/api/profiles/{pid}/emergency/image"): PREVIEW,
    ("POST", "/api/profiles/{pid}/emergency/preview"): PREVIEW, ("PUT", "/api/profiles/{pid}/emergency"): HIDDEN,
    ("PUT", "/api/profiles/{pid}/keydocs"): HIDDEN, ("DELETE", "/api/profiles/{pid}/keydocs/{event}"): HIDDEN,
    ("DELETE", "/api/profiles/{pid}/members/{uid}"): READ_ONLY,
    # editor and owner only: everything that changes the records, imports and exports; reading the lab name map is
    # a viewer's (ALLOW). HIDDEN
    ("GET", "/api/profiles/{pid}/export"): HIDDEN,
    ("POST", "/api/profiles/{pid}/uploads"): HIDDEN, ("PUT", "/api/profiles/{pid}/uploads/{upload_id}/files"): HIDDEN,
    ("POST", "/api/profiles/{pid}/uploads/{upload_id}/finish"): HIDDEN,
    ("GET", "/api/profiles/{pid}/uploads/{upload_id}"): HIDDEN,
    ("DELETE", "/api/profiles/{pid}/uploads/{upload_id}"): HIDDEN,
    ("POST", "/api/profiles/{pid}/uploads/{upload_id}/import"): HIDDEN,
    ("GET", "/api/profiles/{pid}/jobs"): HIDDEN, ("GET", "/api/profiles/{pid}/jobs/{jid}"): HIDDEN,
    ("POST", "/api/profiles/{pid}/jobs/{jid}/confirm"): HIDDEN, ("POST", "/api/profiles/{pid}/jobs/{jid}/discard"): HIDDEN,
    ("POST", "/api/profiles/{pid}/jobs/{jid}/reread"): HIDDEN,
    ("POST", "/api/profiles/{pid}/documents/{doc}/read-results"): HIDDEN,   # an editor's: a document's lab results read as an import (scanned lab results 2, #1672)
    ("POST", "/api/profiles/{pid}/documents/add"): HIDDEN,   # an editor's: documents added (documents 2, #1400)
    ("DELETE", "/api/profiles/{pid}/documents/{doc}"): HIDDEN,   # an editor's: a document added on its own deleted (documents 2, #1400)
    ("PUT", "/api/profiles/{pid}/documents/{doc}/details"): HIDDEN,   # an editor's: a document's catalogue (documents 3, #1401)
    ("POST", "/api/profiles/{pid}/documents/bulk"): HIDDEN,   # an editor's: several documents tagged, re-kinded or filed at once (documents 3, #1401)
    ("GET", "/api/profiles/{pid}/doc-tags"): ALLOW,   # a viewer's: the profile's document tags read (documents 3, #1401)
    ("POST", "/api/profiles/{pid}/doc-tags"): HIDDEN,   # an editor's: a document tag made (documents 3, #1401)
    ("PUT", "/api/profiles/{pid}/doc-tags/{tid}"): HIDDEN,   # an editor's: a document tag renamed or recoloured (documents 3, #1401)
    ("DELETE", "/api/profiles/{pid}/doc-tags/{tid}"): HIDDEN,   # an editor's: a document tag deleted (documents 3, #1401)
    ("POST", "/api/profiles/{pid}/doc-tags/{tid}/restore"): HIDDEN,   # an editor's: a deleted document tag back (documents 3, #1401)
    ("GET", "/api/profiles/{pid}/doc-rules"): ALLOW,   # a viewer's: the profile's document rules read (documents 4, #1402)
    ("POST", "/api/profiles/{pid}/doc-rules"): HIDDEN,   # an editor's: a document rule made (documents 4, #1402)
    ("PUT", "/api/profiles/{pid}/doc-rules/{rid}"): HIDDEN,   # an editor's: a document rule changed or moved (documents 4, #1402)
    ("DELETE", "/api/profiles/{pid}/doc-rules/{rid}"): HIDDEN,   # an editor's: a document rule deleted (documents 4, #1402)
    ("POST", "/api/profiles/{pid}/doc-rules/{rid}/apply"): HIDDEN,   # an editor's: a rule run on every document, or what it would change (documents 4, #1402)
    ("POST", "/api/profiles/{pid}/doc-rules/{rid}/undo"): HIDDEN,   # an editor's: and that undone (documents 4, #1402)
    ("PUT", "/api/profiles/{pid}/doc-views"): READ_ONLY,   # one's own saved views of Documents: every visitor is one account (documents 5, #1402)
    ("POST", "/api/profiles/{pid}/documents/{doc}/links"): HIDDEN,   # an editor's: a document linked to a record (documents 3b, #1766)
    ("DELETE", "/api/profiles/{pid}/documents/{doc}/links/{rec_hash}"): HIDDEN,   # an editor's: and unlinked (documents 3b, #1766)
    ("GET", "/api/profiles/{pid}/doc-zip"): ALLOW,   # several documents as a zip, read only (documents 3, #1401)
    ("POST", "/api/profiles/{pid}/jobs/{jid}/scan"): HIDDEN,   # an editor's: a scanned read's values decided (scanned lab results 3, #1672)
    ("GET", "/api/profiles/{pid}/jobs/{jid}/scan/page/{n}"): HIDDEN,   # an editor's: a page's sealed picture while the read waits (#1672)
    ("GET", "/api/profiles/{pid}/look"): HIDDEN, ("GET", "/api/profiles/{pid}/look/count"): HIDDEN,   # Waiting for you: editors'
    ("POST", "/api/profiles/{pid}/look/marks"): HIDDEN, ("DELETE", "/api/profiles/{pid}/look/marks/{mid}"): HIDDEN,   # Waiting for you's answers: editors' (#1671)
    ("POST", "/api/profiles/{pid}/look/dates"): HIDDEN,   # Waiting for you's Fix the date…: editors' (#1671)
    ("POST", "/api/profiles/{pid}/look/units"): HIDDEN, ("DELETE", "/api/profiles/{pid}/look/units/{cid}"): HIDDEN,   # unit choices: editors' (needs-a-look 4, #1648)
    ("POST", "/api/profiles/{pid}/imports/{iid}/undo"): HIDDEN, ("PUT", "/api/profiles/{pid}/imports/{iid}/name"): HIDDEN,
    ("GET", "/api/profiles/{pid}/edits"): HIDDEN, ("POST", "/api/profiles/{pid}/edits"): HIDDEN,
    ("POST", "/api/profiles/{pid}/edits/result-day"): HIDDEN,
    ("DELETE", "/api/profiles/{pid}/edits/{edit_id}"): HIDDEN, ("GET", "/api/profiles/{pid}/edits/similar"): HIDDEN,
    ("GET", "/api/profiles/{pid}/labmaps"): ALLOW, ("POST", "/api/profiles/{pid}/labmaps"): HIDDEN,
    ("PATCH", "/api/profiles/{pid}/labmaps/{mid}"): HIDDEN, ("DELETE", "/api/profiles/{pid}/labmaps/{mid}"): HIDDEN,
    ("POST", "/api/profiles/{pid}/labmaps/undo/{cid}"): HIDDEN,
    ("POST", "/api/profiles/{pid}/same"): HIDDEN, ("DELETE", "/api/profiles/{pid}/same/{rid}"): HIDDEN,
    ("POST", "/api/profiles/{pid}/manual"): HIDDEN, ("PUT", "/api/profiles/{pid}/costs/mark"): HIDDEN,
    ("POST", "/api/profiles/{pid}/costs/plans"): HIDDEN, ("PUT", "/api/profiles/{pid}/costs/plans/{eid}"): HIDDEN,
    ("DELETE", "/api/profiles/{pid}/costs/plans/{eid}"): HIDDEN,
    ("POST", "/api/profiles/{pid}/costs/bills"): HIDDEN, ("PUT", "/api/profiles/{pid}/costs/bills/{eid}"): HIDDEN,
    ("DELETE", "/api/profiles/{pid}/costs/bills/{eid}"): HIDDEN,
    ("GET", "/api/profiles/{pid}/costs/tax-report"): ALLOW,
    ("POST", "/api/profiles/{pid}/journal"): HIDDEN, ("PUT", "/api/profiles/{pid}/journal/{jid}"): HIDDEN,
    ("DELETE", "/api/profiles/{pid}/journal/{jid}"): HIDDEN,
    ("POST", "/api/profiles/{pid}/journal/group"): HIDDEN, ("PUT", "/api/profiles/{pid}/journal/photos"): HIDDEN,
    ("PUT", "/api/profiles/{pid}/journal/spots/{sid}"): HIDDEN, ("POST", "/api/profiles/{pid}/journal/spots/{sid}/merge"): HIDDEN,
    ("DELETE", "/api/profiles/{pid}/journal/spots/photos/{photo_id}"): HIDDEN,

    ("POST", "/api/profiles/{pid}/medications/reminders"): HIDDEN,
    ("PUT", "/api/profiles/{pid}/medications/reminders/{rid}"): HIDDEN,
    ("PATCH", "/api/profiles/{pid}/medications/reminders/{rid}"): HIDDEN,
    ("DELETE", "/api/profiles/{pid}/medications/reminders/{rid}"): HIDDEN,
    ("POST", "/api/profiles/{pid}/medications/doses"): HIDDEN,
    ("POST", "/api/profiles/{pid}/insurance"): HIDDEN, ("PUT", "/api/profiles/{pid}/insurance/{iid}"): HIDDEN,
    ("DELETE", "/api/profiles/{pid}/insurance/{iid}"): HIDDEN, ("PUT", "/api/profiles/{pid}/insurance/{iid}/{side}"): HIDDEN,
    ("DELETE", "/api/profiles/{pid}/insurance/{iid}/{side}"): HIDDEN,
    ("POST", "/api/profiles/{pid}/insurance/read"): HIDDEN, ("GET", "/api/profiles/{pid}/insurance/suggestions"): HIDDEN,
    ("PUT", "/api/profiles/{pid}/medications/doses/{did}"): HIDDEN,
    ("DELETE", "/api/profiles/{pid}/medications/doses/{did}"): HIDDEN,
    ("POST", "/api/profiles/{pid}/medications/own"): HIDDEN,
    ("PUT", "/api/profiles/{pid}/medications/own/{eid}"): HIDDEN,
    ("DELETE", "/api/profiles/{pid}/medications/own/{eid}"): HIDDEN,
    ("POST", "/api/profiles/{pid}/followups"): HIDDEN, ("PUT", "/api/profiles/{pid}/followups/{fid}"): HIDDEN,
    ("DELETE", "/api/profiles/{pid}/followups/{fid}"): HIDDEN, ("PATCH", "/api/profiles/{pid}/followups/{fid}"): HIDDEN,
    ("PUT", "/api/profiles/{pid}/prep/{prep_id}"): HIDDEN, ("DELETE", "/api/profiles/{pid}/prep/{prep_id}"): HIDDEN,   # visit prep moved or removed: an editor's (#1668)
    ("POST", "/api/profiles/{pid}/prep/{prep_id}/items/{iid}/followup"): HIDDEN,   # a follow-up from a visit prep item: an editor's (visit-prep 7)
    # what's new since the last import (#1670, whats-new 1): what others' imports brought, read ALLOW; the person's own
    # marker (Done) READ_ONLY: the demo keeps it in the browser (whats-new 2)
    ("GET", "/api/profiles/{pid}/news"): ALLOW, ("GET", "/api/profiles/{pid}/news/import/{iid}"): ALLOW,
    ("PUT", "/api/profiles/{pid}/news/seen"): READ_ONLY,
    # what's new on Latest (#1259): each person's own marker, read ALLOW and set READ_ONLY; requests read ALLOW;
    # the rest an editor's (HIDDEN): requests, medications, family, the person, the watch receiver, cycle tracking
    ("GET", "/api/profiles/{pid}/latest/seen"): ALLOW, ("PUT", "/api/profiles/{pid}/latest/seen"): READ_ONLY,
    ("GET", "/api/profiles/{pid}/requests"): ALLOW, ("POST", "/api/profiles/{pid}/requests"): HIDDEN,
    ("PUT", "/api/profiles/{pid}/requests/{rid}"): HIDDEN, ("DELETE", "/api/profiles/{pid}/requests/{rid}"): HIDDEN,
    ("PUT", "/api/profiles/{pid}/requests/{rid}/import"): HIDDEN,
    ("GET", "/api/profiles/{pid}/appeals"): ALLOW, ("POST", "/api/profiles/{pid}/appeals"): HIDDEN,   # appeals of claims (#1673)
    ("PUT", "/api/profiles/{pid}/appeals/{aid}"): HIDDEN, ("DELETE", "/api/profiles/{pid}/appeals/{aid}"): HIDDEN,
    ("PUT", "/api/profiles/{pid}/appeals/{aid}/show"): READ_ONLY,   # an appeal's words in one's own calendar feed: a viewer's own choice (claim appeals 2)
    ("PUT", "/api/profiles/{pid}/medications/listed"): HIDDEN, ("PUT", "/api/profiles/{pid}/medications/hidden"): HIDDEN,
    ("POST", "/api/profiles/{pid}/medications/stopped"): HIDDEN,
    ("POST", "/api/profiles/{pid}/medications/again"): HIDDEN, ("PUT", "/api/profiles/{pid}/medications/taking"): HIDDEN,
    ("PUT", "/api/profiles/{pid}/medications/supply"): HIDDEN,   # refill running low (#1667, refill 4): its numbers set,
    ("POST", "/api/profiles/{pid}/medications/supply/counts"): HIDDEN,   # a count noted and removed (editors')
    ("DELETE", "/api/profiles/{pid}/medications/supply/counts/{i}"): HIDDEN,
    ("POST", "/api/profiles/{pid}/family/own"): HIDDEN,
    ("PUT", "/api/profiles/{pid}/family/own/{eid}"): HIDDEN,
    ("DELETE", "/api/profiles/{pid}/family/own/{eid}"): HIDDEN, ("PUT", "/api/profiles/{pid}/family/hidden"): HIDDEN,
    ("PUT", "/api/profiles/{pid}/person"): HIDDEN, ("POST", "/api/profiles/{pid}/person/heights"): HIDDEN,
    ("DELETE", "/api/profiles/{pid}/person/heights/{day}"): HIDDEN,
    ("GET", "/api/profiles/{pid}/watch/receiver"): HIDDEN,
    ("GET", "/api/profiles/{pid}/cycle"): HIDDEN,
    ("POST", "/api/profiles/{pid}/watch/receiver/rotate"): HIDDEN,
    # connected sources and SMART Health Links: outside contact and an editor's: HIDDEN
    ("POST", "/api/profiles/{pid}/shl/inspect"): HIDDEN, ("POST", "/api/profiles/{pid}/shl/import"): HIDDEN,
    ("POST", "/api/profiles/{pid}/connect/start"): HIDDEN,
    ("POST", "/api/profiles/{pid}/connections/{cid}/sync"): HIDDEN,
    ("POST", "/api/profiles/{pid}/connections/{cid}/reconnect"): HIDDEN,
    ("PATCH", "/api/profiles/{pid}/connections/{cid}"): HIDDEN,
    ("POST", "/api/profiles/{pid}/connections/{cid}/remove"): HIDDEN,
    ("POST", "/api/profiles/{pid}/connections/{cid}/attachments/{sid}/fetch"): HIDDEN,
    ("POST", "/api/profiles/{pid}/connections/{cid}/disconnect"): HIDDEN,
    # owners only: the profile, its members, activity, share links and cycle tracking: HIDDEN
    ("DELETE", "/api/profiles/{pid}"): HIDDEN, ("PATCH", "/api/profiles/{pid}"): HIDDEN,
    ("PUT", "/api/profiles/{pid}/members"): HIDDEN, ("GET", "/api/profiles/{pid}/activity"): HIDDEN,
    ("GET", "/api/profiles/{pid}/links"): HIDDEN, ("POST", "/api/profiles/{pid}/links"): HIDDEN,
    ("DELETE", "/api/profiles/{pid}/links/{lid}"): HIDDEN,
    ("PUT", "/api/profiles/{pid}/cycle"): HIDDEN, ("POST", "/api/profiles/{pid}/cycle/delete"): HIDDEN,
    # admin: accounts and the install: HIDDEN (no demo visitor is an admin); outside contact's log and tests too
    ("GET", "/api/users"): HIDDEN, ("POST", "/api/users"): HIDDEN, ("PATCH", "/api/users/{uid}"): HIDDEN,
    ("DELETE", "/api/users/{uid}"): HIDDEN, ("GET", "/api/activity"): HIDDEN,
    ("GET", "/api/ownerless"): HIDDEN, ("POST", "/api/ownerless/{pid}/owner"): HIDDEN,
    ("GET", "/api/security/notice"): HIDDEN, ("POST", "/api/security/notice/dismiss"): HIDDEN,
    ("GET", "/api/settings"): HIDDEN, ("PATCH", "/api/settings"): HIDDEN,
    ("GET", "/api/settings/install"): HIDDEN, ("PUT", "/api/settings/install/{key}"): HIDDEN,
    ("POST", "/api/settings/install/reset"): HIDDEN,
    ("POST", "/api/settings/install/{key}/effects"): HIDDEN, ("GET", "/api/settings/host"): HIDDEN,
    ("GET", "/api/settings/phone"): HIDDEN,
    ("GET", "/api/settings/install/backups-logging"): HIDDEN,
    ("GET", "/api/settings/install/about"): HIDDEN,
    ("GET", "/api/settings/install/demo"): HIDDEN, ("POST", "/api/settings/install/demo"): HIDDEN,
    ("DELETE", "/api/settings/install/demo"): HIDDEN,
    ("GET", "/api/settings/install/restart"): HIDDEN, ("PUT", "/api/settings/install/restart/values"): HIDDEN,
    ("POST", "/api/settings/install/restart"): HIDDEN,
    ("PUT", "/api/outside/proxy-password"): HIDDEN,
    ("POST", "/api/outside/test"): HIDDEN, ("POST", "/api/outside/clear"): HIDDEN,
    ("GET", "/api/outside/log"): HIDDEN,
    ("GET", "/api/settings/install/instance"): HIDDEN, ("PUT", "/api/settings/install/defaults/{key}"): HIDDEN,
    ("POST", "/api/settings/install/updates/check"): HIDDEN,
    ("POST", "/api/settings/install/updates/seen"): HIDDEN,
    ("GET", "/api/settings/install/updates/oneclick"): HIDDEN, ("POST", "/api/settings/install/updates/apply"): HIDDEN,
    ("POST", "/api/settings/install/updates/cancel"): HIDDEN, ("GET", "/api/settings/install/updates/run"): HIDDEN,   # (#1598) apply and cancel refuse in the demo (§5.11)
    ("POST", "/api/settings/install/taken/seen"): HIDDEN,
    # Text recognition (#1129) is an admin's: HIDDEN; a document's text is a viewer's read (ALLOW) and the search of
    # documents' text saves nothing (PREVIEW); lab maps, connected sources and backups are an admin's: HIDDEN
    ("GET", "/api/settings/install/ocr"): HIDDEN, ("PUT", "/api/settings/install/ocr/languages/{name}"): HIDDEN,
    ("POST", "/api/settings/install/ocr/download"): HIDDEN, ("DELETE", "/api/settings/install/ocr/languages/{code}"): HIDDEN,
    ("GET", "/api/profiles/{pid}/document-text/{doc}"): ALLOW, ("POST", "/api/profiles/{pid}/documents/search"): PREVIEW,
    ("GET", "/api/labmaps"): HIDDEN, ("PATCH", "/api/labmaps/{mid}"): HIDDEN, ("DELETE", "/api/labmaps/{mid}"): HIDDEN,
    ("POST", "/api/labmaps/undo/{cid}"): HIDDEN,
    ("GET", "/api/connect/sources"): HIDDEN, ("POST", "/api/connect/sources"): HIDDEN,
    ("PATCH", "/api/connect/sources/{cid}"): HIDDEN, ("DELETE", "/api/connect/sources/{cid}"): HIDDEN,
    ("POST", "/api/connect/sources/{cid}/test"): HIDDEN,
    ("GET", "/api/backups"): HIDDEN, ("POST", "/api/backups"): HIDDEN, ("POST", "/api/backups/check"): HIDDEN,
    ("PUT", "/api/backups/schedule"): HIDDEN, ("DELETE", "/api/backups/replaced/{name}"): HIDDEN,
    # off-site copies (#156): an admin's, as backups are, and nothing leaves the demo
    ("GET", "/api/offsite"): HIDDEN, ("POST", "/api/offsite/test"): HIDDEN, ("PUT", "/api/offsite"): HIDDEN,
    ("PUT", "/api/offsite/policy"): HIDDEN, ("POST", "/api/offsite/phrase"): HIDDEN,
    ("POST", "/api/offsite/phrase/confirm"): HIDDEN, ("POST", "/api/offsite/send"): HIDDEN,
    ("POST", "/api/offsite/check"): HIDDEN, ("POST", "/api/offsite/fetch"): HIDDEN,
    ("DELETE", "/api/offsite/copies/{name}"): HIDDEN, ("POST", "/api/offsite/off"): HIDDEN,
    # outside contact and the directory: the provider directory's lists, fetched when an admin asks (#992): HIDDEN
    ("GET", "/api/provider-directory"): HIDDEN, ("POST", "/api/provider-directory/update"): HIDDEN,
}

# the pages a visitor sees: the app's own, read-only; never setup, admin, import, sources, connect or a share link's
DEMO_PAGES = frozenset({"index.html", "account.html", "settings.html", "summary.html", "guide.html", "providers.html",
                        "sharing.html", "household.html", "help.html", "login.html", "manifest.webmanifest", "sw.js"})
DEMO_DIRS = ("css/", "js/", "fonts/", "icons/")


def _gets_hidden(method: str) -> Verdict:
    """A route the table doesn't list: a read is HIDDEN, anything else READ_ONLY."""
    return HIDDEN if method in ("GET", "HEAD") else READ_ONLY


def demo_answer(v: Verdict) -> Optional[JSONResponse]:
    """None lets ALLOW and PREVIEW through; READ_ONLY is a 403 saying so, HIDDEN a plain 404."""
    if v is ALLOW or v is PREVIEW:
        return None
    if v is READ_ONLY:
        return JSONResponse({"detail": READ_ONLY_SAID, "code": READ_ONLY_CODE}, 403)
    return JSONResponse({"detail": NOT_FOUND_SAID}, 404)


# ---------------------------------------------------------------- the sharing port's (#1339)
LISTENER = "sanguity.listener"   # the scope key the listener a request came in on marks it with
SHARING_MODE = "sharing"

# Deny by default: only these answer on the sharing port, every other route is HIDDEN whatever the method. Adding a key
# here puts a route on the internet (#1339), so it needs the security review's sign-off. The calendar feed is one route
# answering GET and HEAD, so both are listed.
SHARING: dict[Route, Verdict] = {
    ("POST", "/api/share/view"): ALLOW,
    ("GET", "/api/profiles/{pid}/calendar.ics"): ALLOW,
    ("HEAD", "/api/profiles/{pid}/calendar.ics"): ALLOW,
}

# the share page and exactly the files it loads (www/share.html's src/href, its stylesheets' fonts); no manifest, no
# folder served whole. tests/test_sharing_port.py keeps this equal to the files; the server never parses HTML.
SHARING_PAGES = frozenset({
    "share.html",
    "css/tokens.css", "css/base.css", "css/app.css", "css/share.css",   # (#1321: the share page's own rules, no data)
    "fonts/inter-v4.001-latin.woff2", "fonts/inter-v4.001-latin-ext.woff2",
    "js/theme.js", "js/util.js", "js/util-app.js", "js/dates.js", "js/ranges.js", "js/chartkit.js", "js/units.js",
    "js/lab-ledger.js", "js/share.js",
    "icons/sprite.svg", "icons/apple-touch-icon.png",
})


# ---------------------------------------------------------------- phone mode (phone.py)
PHONE_MODE = "phone"   # the mark a caller in the app's own process puts in its scope, under LISTENER
PHONE_REFUSED = "phone-unmarked"   # never in MODES: everything refused

# Deny by default: only these answer, every other route is HIDDEN whatever the method, and no page is served. There is no
# sign-in in this mode, so adding a key here needs the security review's sign-off.
PHONE: dict[Route, Verdict] = {
    ("GET", "/api/me"): ALLOW,
    ("POST", "/api/profiles"): ALLOW,
    # the backup file and its password (phone_backup.py)
    ("GET", "/api/phone/backup"): ALLOW, ("POST", "/api/phone/backup"): ALLOW,
    ("POST", "/api/phone/backup/done"): ALLOW,
    ("GET", "/api/phone/backup/password"): ALLOW, ("POST", "/api/phone/backup/password"): ALLOW,
    ("DELETE", "/api/phone/backup/password"): ALLOW,
    # an import's review in words, its answers, and its save (phone_review.py)
    ("GET", "/api/profiles/{pid}/jobs/{jid}/review"): ALLOW, ("POST", "/api/profiles/{pid}/jobs/{jid}/review"): ALLOW,
    ("POST", "/api/profiles/{pid}/jobs/{jid}/add"): ALLOW,
    # what holds no records but is a photo or a PDF, kept as a document (phone_keep.py)
    ("POST", "/api/profiles/{pid}/jobs/{jid}/keep"): ALLOW,
    ("GET", "/api/phone/reminders"): ALLOW,   # when the phone's own notifications come, over all profiles (phone_reminders.py)
    # Medications and today's doses (phone_meds.py)
    ("GET", "/api/profiles/{pid}/phone/medications"): ALLOW, ("GET", "/api/profiles/{pid}/phone/medications/{key}"): ALLOW,
    ("POST", "/api/profiles/{pid}/phone/doses"): ALLOW, ("DELETE", "/api/profiles/{pid}/phone/doses/{did}"): ALLOW,
    # one that came from a file marked as stopped or started again, and that taken back (phone_taking.py)
    ("POST", "/api/profiles/{pid}/phone/medications/{key}/taking"): ALLOW, ("DELETE", "/api/profiles/{pid}/phone/medications/taking/{which}"): ALLOW,
    # a medication's schedule lines (phone_schedule.py)
    ("GET", "/api/profiles/{pid}/phone/medications/{key}/schedule"): ALLOW, ("POST", "/api/profiles/{pid}/phone/medications/{key}/schedule"): ALLOW,
    ("PUT", "/api/profiles/{pid}/phone/medications/{key}/schedule/{rid}"): ALLOW, ("PATCH", "/api/profiles/{pid}/phone/medications/{key}/schedule/{rid}"): ALLOW,
    ("DELETE", "/api/profiles/{pid}/phone/medications/{key}/schedule/{rid}"): ALLOW,
    # a medication of their own, added, changed and removed (routes_phone_own.py, before routes_meds.py's)
    ("POST", "/api/profiles/{pid}/medications/own"): ALLOW, ("PUT", "/api/profiles/{pid}/medications/own/{eid}"): ALLOW,
    ("DELETE", "/api/profiles/{pid}/medications/own/{eid}"): ALLOW,
    # results and visits typed in (phone_type.py); taken away by the import's undo
    ("GET", "/api/profiles/{pid}/phone/type"): ALLOW, ("POST", "/api/profiles/{pid}/phone/type"): ALLOW,
    # the Timeline and one record (phone_timeline.py), and the corrections made there (routes_edits.PHONE_EDITS alone) with
    # their undo; the same result from two sources, or not, and its undo
    ("GET", "/api/profiles/{pid}/phone/timeline"): ALLOW, ("GET", "/api/profiles/{pid}/phone/records/{event}"): ALLOW,
    ("POST", "/api/profiles/{pid}/edits"): ALLOW, ("DELETE", "/api/profiles/{pid}/edits/{edit_id}"): ALLOW,
    ("POST", "/api/profiles/{pid}/same"): ALLOW, ("DELETE", "/api/profiles/{pid}/same/{rid}"): ALLOW,
    # Labs and one lab's page (phone_labs.py), and that they've been looked at (routes_latest.py)
    ("GET", "/api/profiles/{pid}/phone/labs"): ALLOW, ("GET", "/api/profiles/{pid}/phone/labs/{key}"): ALLOW,
    ("PUT", "/api/profiles/{pid}/latest/seen"): ALLOW,
    # the Overview (phone_overview.py), and that what a file brought has been seen there (routes_news.py)
    ("GET", "/api/profiles/{pid}/phone/overview"): ALLOW, ("PUT", "/api/profiles/{pid}/news/seen"): ALLOW,
    # Documents, one in words, how many pages it has, a page of it as a picture, and a plain copy for the save sheet (phone_documents.py). Deleting
    # one isn't open: it goes with its import's undo
    ("GET", "/api/profiles/{pid}/phone/documents"): ALLOW, ("GET", "/api/profiles/{pid}/phone/documents/{doc}"): ALLOW,
    ("GET", "/api/profiles/{pid}/phone/documents/{doc}/pages"): ALLOW, ("GET", "/api/profiles/{pid}/phone/documents/{doc}/pages/{n}"): ALLOW,
    ("POST", "/api/profiles/{pid}/phone/documents/{doc}/copy"): ALLOW, ("POST", "/api/profiles/{pid}/phone/documents/{doc}/copy/done"): ALLOW,
    # files picked, as an import (phone_add.py), then its review, save and undo as any import's
    ("POST", "/api/profiles/{pid}/phone/add"): ALLOW, ("POST", "/api/phone/reading/stop"): ALLOW,
    # pages scanned, as one document, and that they were given up; how many documents' words are being read (phone_words.py)
    ("POST", "/api/profiles/{pid}/phone/scan"): ALLOW, ("POST", "/api/phone/scan/done"): ALLOW,
    ("GET", "/api/profiles/{pid}/phone/words"): ALLOW,
    ("GET", "/api/uploads/limits"): ALLOW,
    ("GET", "/api/profiles/{pid}/jobs"): ALLOW, ("GET", "/api/profiles/{pid}/jobs/{jid}"): ALLOW,
    # (saved, and read again, by /add alone, which refuses while something is still asked: never by /confirm or /reread)
    ("POST", "/api/profiles/{pid}/jobs/{jid}/discard"): ALLOW,
    ("GET", "/api/profiles/{pid}/imports"): ALLOW, ("POST", "/api/profiles/{pid}/imports/{iid}/undo"): ALLOW,
    # More (phone_more.py): what was changed, what has no screen, the profile's fields, one of a few at a time; the profile
    # removed, its name typed again; everything in it as a file for the save sheet (phone_export.py)
    ("GET", "/api/profiles/{pid}/phone/changes"): ALLOW, ("GET", "/api/profiles/{pid}/phone/also"): ALLOW,
    ("GET", "/api/profiles/{pid}/phone/profile"): ALLOW, ("PUT", "/api/profiles/{pid}/phone/profile"): ALLOW,
    ("DELETE", "/api/profiles/{pid}"): ALLOW,
    ("POST", "/api/profiles/{pid}/phone/export"): ALLOW, ("DELETE", "/api/profiles/{pid}/phone/export"): ALLOW,
}


def phone_answer(v: Verdict) -> Optional[Response]:
    """None lets ALLOW through; anything else is a 404."""
    return None if v is ALLOW else demo_answer(HIDDEN)


# ---------------------------------------------------------------- (#1598) while an update's freeze is on
# Every page and every read go on; every write waits (503, Retry-After: 60), but the freeze's own way out: signing
# out, proving it's you (Cancel needs a fresh check) and Cancel. updater.py says when it's on.
UPDATING_MODE, UPDATING_CODE = "updating", "updating"
UPDATING: dict[Route, Verdict] = {
    ("POST", "/api/logout"): ALLOW,
    ("POST", "/api/me/reauth"): ALLOW, ("POST", "/api/me/reauth/passkey/options"): ALLOW,
    ("POST", "/api/me/reauth/passkey"): ALLOW,
    ("POST", "/api/settings/install/updates/cancel"): ALLOW,
}


def _writes_wait(method: str) -> Verdict:
    return ALLOW if method in ("GET", "HEAD") else READ_ONLY


def updating_answer(v: Verdict) -> Optional[Response]:
    """READ_ONLY: 503 with the version it's updating to; anything else goes through (HIDDEN, no route matched:
    FastAPI's own 404 or 405)."""
    if v is not READ_ONLY:
        return None
    f = updater.frozen() or {}
    return JSONResponse({"detail": updater.FROZEN_SAID.format(to=f.get("to", "a new version")), "code": UPDATING_CODE},
                        status_code=503, headers={"Retry-After": "60"})


def sharing_answer(v: Verdict) -> Optional[Response]:
    """None lets ALLOW through; anything else is the share route's own bare 404, so a refused route and a wrong token
    answer the same."""
    if v is ALLOW:
        return None
    from .routes_share_links import _bare   # here, not at the top: the routes import the app's modules
    return _bare()


def not_found(mode: str) -> Response:
    """The mode's answer for a path it doesn't serve: for "sharing" the share route's bare 404, so nothing there tells
    a refused route from a wrong token; demo's JSON 404 otherwise (demo, and a mark no Mode has: refused all the same)."""
    if mode == SHARING_MODE:
        from .routes_share_links import _bare   # here, not at the top: the routes import the app's modules
        return _bare()
    return demo_answer(HIDDEN)


MODES: dict[str, Mode] = {
    "demo": Mode(DEMO, _gets_hidden, demo_answer, DEMO_PAGES, DEMO_DIRS),
    SHARING_MODE: Mode(SHARING, lambda m: HIDDEN, sharing_answer, SHARING_PAGES, ()),
    PHONE_MODE: Mode(PHONE, lambda m: HIDDEN, phone_answer),
    UPDATING_MODE: Mode(UPDATING, _writes_wait, updating_answer, frozenset(), ("",)),   # every page
}


# ---------------------------------------------------------------- the app's routes
_routes: dict[int, list[APIRoute]] = {}


def forget_routes():
    """Drop the cached routes (tests that change an app's routes)."""
    _routes.clear()


def api_routes(app) -> list[APIRoute]:
    """The app's leaf API routes under /api/, included routers walked into, in routing order; cached per app."""
    got = _routes.get(id(app))
    if got is None:
        def walk(rs):
            for r in rs:
                if hasattr(r, "original_router"):   # FastAPI keeps an included router as one entry
                    yield from walk(r.original_router.routes)
                else:
                    yield r
        got = _routes[id(app)] = [r for r in walk(app.routes) if isinstance(r, APIRoute) and r.path.startswith("/api/")]
    return got


def api_pairs(app) -> set[Route]:
    """Every (method, template) the app answers, as tests/test_security_refresh.py counts them: HEAD only where a
    route answers HEAD alone."""
    return {(m, r.path) for r in api_routes(app) for m in (r.methods - {"HEAD"} or {"HEAD"})}


def route_of(scope) -> Optional[Route]:
    """(method, template) of the first API route that fully matches the request, or None (no such route, a method it
    doesn't answer, or a path outside /api/)."""
    if not scope.get("path", "").startswith("/api/"):
        return None
    for r in api_routes(scope["app"]):
        if r.matches(scope)[0] is Match.FULL:
            return (scope["method"], r.path)
    return None


def reads_json(scope) -> bool:
    """Whether the route the request goes to takes a JSON body, which FastAPI parses before the route runs."""
    return next((r.body_field is not None for r in api_routes(scope["app"]) if r.matches(scope)[0] is Match.FULL), False)


def mode_of(scope) -> Optional[str]:
    """The mode the request is served in: the listener's mark always wins, then demo mode, then an update's freeze
    (#1598); None for the normal app. Only the mark the listener sets in the scope counts, never a header. A mark with no
    table (a mistyped listener) is returned as it is, an unknown mode, so verdict refuses everything: fail closed. So is
    PHONE_REFUSED: a request without a mark in phone mode, and the phone mark outside it."""
    mark = scope.get(LISTENER)
    if (mark is None and config.PHONE) or (mark == PHONE_MODE and not config.PHONE):
        return PHONE_REFUSED
    return mark if mark is not None else ("demo" if config.DEMO else (UPDATING_MODE if updater.frozen() is not None else None))


def on_sharing(scope) -> bool:
    """(#1339, sharing-port 4) Whether the request came in on the sharing listener: its mark in the scope, never a
    header. The routes it allows answer only links and feeds marked for the internet there."""
    return scope.get(LISTENER) == SHARING_MODE


def verdict(mode: str, method: str, template: Optional[str]) -> Verdict:
    """The verdict for a request: HIDDEN for an unknown mode or when no route matched; the table's entry, else the
    mode's verdict for a route it doesn't list."""
    m = MODES.get(mode)
    if m is None or template is None:
        return HIDDEN
    v = m.table.get((method, template))
    return v if v is not None else m.absent(method)


def pages(mode: str) -> frozenset[str]:
    """The www-relative files the mode serves; none for an unknown mode."""
    m = MODES.get(mode)
    return m.pages if m else frozenset()


def served(mode: str, path: str) -> bool:
    """Whether the mode serves this non-API path (the URL base already taken off): one of its pages, or a file in one
    of its folders; never a path with a ".." segment or a backslash."""
    m = MODES.get(mode)
    if m is None:
        return False
    if path in ("", "/"):
        path = "/index.html"
    if "\\" in path or ".." in path.split("/"):
        return False
    rel = path.lstrip("/")
    return rel in m.pages or any(rel.startswith(d) for d in m.dirs)


def unclassified(mode: str, app) -> tuple[set[Route], set[Route]]:
    """(routes the mode's table has no entry for, entries for routes the app doesn't have)."""
    m = MODES.get(mode)
    table = set(m.table) if m else set()
    have = api_pairs(app)
    return have - table, table - have
