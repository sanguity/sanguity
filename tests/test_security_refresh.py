#!/usr/bin/env python3
"""The security review's refresh (#203, docs/security-review.md): checks that keep its findings true.

- Every API route is listed here with what it needs: no session, a session (any_user, settled, user), an admin, and
  for a profile's routes the role need() checks. A new route, or a changed check, fails until this table (and the
  review's "Who can reach what") is updated.
- Who can reach what, for real: an owner, an editor, a viewer, an account the profile isn't shared with, an admin
  who isn't a member, and someone holding only a share link or a calendar feed's address. Every answer is no-store.
- Every text column in the database is either encrypted at rest (atrest.FIELDS) or listed here as plain on purpose,
  with why; so are the settings kept in plain text.
- A failed import, pull or request is logged with where it happened, never the exception's message, which can quote
  a file's name or a record (main.QuietTracebacks).
- nginx keeps no access log, whose request lines would name uploaded files, searches and sign-in codes.

Fictional data only.

  python3 tests/test_security_refresh.py
"""
import ast, inspect, io, json, logging, os, re, shutil, subprocess, sys, tempfile, textwrap, time, unittest, urllib.parse
from unittest import mock
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-security-test-")
os.environ["CONNECTED_SOURCES"] = "1"   # connected sources on, as before #1096 made them a switch, off by default
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_BACKUPS=os.path.join(TMP, "backups"), SANGUITY_WATCH_KEYS=os.path.join(TMP, "watch-keys", "keys.json"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
for d in ("records", "keys", "backups", "watch-keys"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from fastapi.routing import APIRoute   # noqa: E402
from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, atrest, crypto, db as dbm, jobs, main, med_supply, profiles as prof, records, settings, uploads, visitprep, whats_new   # noqa: E402
import given   # noqa: E402  (#1158: a setting as the app holds it)

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = {"olive": "harbour lantern pebble crow", "eddie": "seventeen quiet orange kites", "vera": "maple tunnel brisk saddle",
      "stan": "willow kettle amber stone", "ada": "a stranger to every record"}
D = lambda n: (date.today() + timedelta(days=n)).isoformat()
DATA = {"built": "2026-11-01T00:00:00+00:00", "source": "fictional",
        "events": [{"id": 1, "t": D(-30) + "T09:00:00", "k": "visit", "title": "Annual physical", "sub": "Dr. Fictional Example"}],
        "labs": [{"name": "Hemoglobin", "unit": "g/dL", "panel": "CBC", "n": 1, "txt": [], "pts": [[D(-30) + "T08:00:00", 13.1, 12, 16, ""]]}],
        "upcoming": [{"t": D(12) + "T10:30:00", "title": "Follow-up visit", "who": "Dr. Fictional Example", "where": "Riverside Clinic"}]}

# ---------------------------------------------------------------- every API route, and what it needs
# (method, path): (gate, role). gate: "none" (no session: the token in the request is the credential, or there is
# none), "any_user" (signed in, perhaps with a password change pending), "settled", "user" (nothing left to set
# up), "admin" (an admin with a second factor, main.admin). role: the least role main.need() checks on the profile.
NONE, ANY, SETTLED, USER, ADMIN = "none", "any_user", "settled", "user", "admin"
ROUTES = {
    ("GET", "/api/setup"): (NONE, None), ("POST", "/api/setup"): (NONE, None),
    ("POST", "/api/login"): (NONE, None), ("POST", "/api/login/code"): (NONE, None),
    ("POST", "/api/login/passkey/options"): (NONE, None), ("POST", "/api/login/passkey"): (NONE, None),
    ("POST", "/api/logout"): (NONE, None), ("GET", "/api/healthz"): (NONE, None),
    ("POST", "/api/share/view"): (NONE, None),                         # the share link's token, in the body
    ("GET", "/api/profiles/{pid}/calendar.ics"): (NONE, None),        # the feed's token, in the address
    ("GET", "/api/me"): (ANY, None), ("POST", "/api/me/password"): (ANY, None),
    ("GET", "/api/sessions"): (ANY, None), ("DELETE", "/api/sessions/{sid}"): (ANY, None),
    ("POST", "/api/sessions/revoke-others"): (ANY, None),
    ("GET", "/api/me/2fa"): (SETTLED, None), ("POST", "/api/me/2fa/start"): (SETTLED, None),
    ("POST", "/api/me/2fa/confirm"): (SETTLED, None), ("POST", "/api/me/2fa/recovery-codes"): (SETTLED, None),
    ("POST", "/api/me/2fa/off"): (SETTLED, None), ("GET", "/api/me/passkeys"): (SETTLED, None),
    ("POST", "/api/me/passkeys/options"): (SETTLED, None), ("POST", "/api/me/passkeys"): (SETTLED, None),
    ("PATCH", "/api/me/passkeys/{pk}"): (SETTLED, None), ("DELETE", "/api/me/passkeys/{pk}"): (SETTLED, None),
    ("POST", "/api/me/reauth"): (USER, None), ("POST", "/api/me/reauth/passkey/options"): (USER, None),
    ("POST", "/api/me/reauth/passkey"): (USER, None),
    # sign in with OIDC (#1109): the provider's name and the flow, for anyone; one's own identities; the provider's
    # settings and an account's identities, an admin's
    ("GET", "/api/login/oidc"): (NONE, None), ("POST", "/api/login/oidc/start"): (NONE, None),
    ("POST", "/api/login/oidc/return"): (NONE, None),
    ("GET", "/api/me/oidc"): (SETTLED, None), ("POST", "/api/me/oidc/start"): (SETTLED, None),
    ("DELETE", "/api/me/oidc/{iid}"): (SETTLED, None), ("POST", "/api/me/reauth/oidc/start"): (SETTLED, None),
    ("GET", "/api/settings/install/oidc"): (ADMIN, None), ("PUT", "/api/settings/install/oidc"): (ADMIN, None),
    ("POST", "/api/settings/install/oidc/test"): (ADMIN, None),
    ("POST", "/api/users/{uid}/oidc"): (ADMIN, None), ("DELETE", "/api/users/{uid}/oidc/{iid}"): (ADMIN, None),
    # notifications (#1130): the install's server, its token and Test, an admin's; each person's own choices, for the
    # profiles they can see (the body's profile: need(..., "viewer"))
    ("GET", "/api/settings/install/notify"): (ADMIN, None), ("PUT", "/api/settings/install/notify/token"): (ADMIN, None),
    ("POST", "/api/settings/install/notify/test"): (ADMIN, None),
    ("GET", "/api/me/notify"): (USER, None), ("PUT", "/api/me/notify"): (USER, "viewer"),
    ("POST", "/api/me/notify/topic"): (USER, None), ("POST", "/api/me/notify/test"): (USER, None),   # one's own topic
    ("DELETE", "/api/me/notify/renewed"): (USER, None),                # its new-topic mark taken off (#1558)
    # anyone signed in: nothing of anyone's records
    ("POST", "/api/profiles"): (USER, None), ("GET", "/api/uploads/limits"): (USER, None), ("GET", "/api/lab-names"): (USER, None),
    ("GET", "/api/lab-test-pages"): (USER, None),                     # "What is this test?" pages: the app's own table (#163)
    ("GET", "/api/import/templates/lab-results.csv"): (USER, None),   # the lab spreadsheet template: the app's own file, nothing of anyone's (#1383)  # owner OK 2026-12-18
    ("GET", "/api/explanations"): (USER, None),   # what records mean: the app's own text (#1520)
    ("GET", "/api/household"): (USER, None),   # Household: today across the profiles one is on, only those (#1669)
    ("GET", "/api/settings/user"): (USER, None), ("PUT", "/api/settings/user/{key}"): (USER, None),
    ("GET", "/api/settings/user/sections"): (USER, None), ("POST", "/api/settings/user/reset"): (USER, None),
    ("GET", "/api/directory"): (USER, None), ("GET", "/api/directory/entry"): (USER, None),
    ("GET", "/api/outside"): (USER, None),                             # each person's own profiles' entries
    ("POST", "/api/connect/return"): (USER, "editor"),                 # on the profile the sign-in was started for
    # a profile's: viewers
    ("GET", "/api/profiles/{pid}/data"): (USER, "viewer"), ("GET", "/api/profiles/{pid}/watch"): (USER, "viewer"),
    ("GET", "/api/profiles/{pid}/details"): (USER, "viewer"),   # records' details, as the page opens them (#217)
    ("GET", "/api/profiles/{pid}/visit-workouts"): (USER, "viewer"),   # the visits workout rules count, matched here (#1468)
    ("GET", "/api/profiles/{pid}/watch/ecg/{name}"): (USER, "viewer"),   # an ECG recording's samples (#182)
    ("GET", "/api/profiles/{pid}/documents"): (USER, "viewer"),   # the Documents tab's list (#1399)
    ("GET", "/api/profiles/{pid}/documents/{doc}"): (USER, "viewer"),
    ("HEAD", "/api/profiles/{pid}/documents/{doc}"): (USER, "viewer"),   # its size (#1113)
    ("GET", "/api/profiles/{pid}/documents/{doc}/{part:path}"): (USER, "viewer"),
    ("GET", "/api/profiles/{pid}/members"): (USER, "viewer"), ("GET", "/api/profiles/{pid}/imports"): (USER, "viewer"),
    ("GET", "/api/profiles/{pid}/settings"): (USER, "viewer"), ("GET", "/api/profiles/{pid}/settings/sections"): (USER, "viewer"),
    ("PUT", "/api/profiles/{pid}/settings/{key}"): (USER, "viewer"),   # then the setting's own scope (settings.may_change)
    ("DELETE", "/api/profiles/{pid}/settings/{key}"): (USER, "viewer"),
    ("POST", "/api/profiles/{pid}/settings/reset"): (USER, "viewer"),
    ("PUT", "/api/profiles/{pid}/settings/{key}/name"): (USER, "viewer"),
    ("GET", "/api/profiles/{pid}/condition-presets"): (USER, "editor"),   # Start from a condition (#186): fills in settings
    ("GET", "/api/profiles/{pid}/connections"): (USER, "viewer"), ("GET", "/api/profiles/{pid}/connections/warnings"): (USER, "viewer"),
    ("GET", "/api/profiles/{pid}/calendar"): (USER, "viewer"), ("POST", "/api/profiles/{pid}/calendar"): (USER, "viewer"),
    ("POST", "/api/profiles/{pid}/calendar/rotate"): (USER, "viewer"), ("PATCH", "/api/profiles/{pid}/calendar"): (USER, "viewer"),
    ("DELETE", "/api/profiles/{pid}/calendar"): (USER, "viewer"),
    ("DELETE", "/api/profiles/{pid}/calendar/{feed_id}"): (USER, "viewer"),   # anyone's: owners only (in the route)
    ("GET", "/api/profiles/{pid}/journal"): (USER, "viewer"),
    ("GET", "/api/profiles/{pid}/journal/photos/{photo_id}"): (USER, "viewer"),   # a journal entry's photo (#161)

    ("GET", "/api/profiles/{pid}/medications/reminders"): (USER, "viewer"),   # medication reminders (#162)
    ("GET", "/api/profiles/{pid}/medications/doses"): (USER, "viewer"),       # the medication log (#235)
    ("GET", "/api/profiles/{pid}/insurance"): (USER, "viewer"), ("GET", "/api/profiles/{pid}/insurance/{iid}/{side}"): (USER, "viewer"),   # #1137
    ("GET", "/api/profiles/{pid}/medications/entries"): (USER, "viewer"),     # your own medications and changes (#1091)
    ("GET", "/api/profiles/{pid}/medications/supply"): (USER, "viewer"),      # refill running low (#1667, refill 4): each count  # owner OK 2026-12-18
    ("GET", "/api/profiles/{pid}/person"): (USER, "viewer"),           # about this person (#194)
    ("GET", "/api/profiles/{pid}/summary"): (USER, "viewer"),   # (visit-prep 5, #1668: PUT …/summary/questions removed; owner OK 2026-12-17)
    ("POST", "/api/profiles/{pid}/summary/preview"): (USER, "viewer"), ("POST", "/api/profiles/{pid}/summary/pdf"): (USER, "viewer"), ("POST", "/api/profiles/{pid}/summary/lab-day"): (USER, "viewer"),
    ("GET", "/api/profiles/{pid}/prep"): (USER, "viewer"), ("POST", "/api/profiles/{pid}/prep"): (USER, "viewer"),   # visit prep (#1668): a viewer's own items and an appointment's prep row  # owner OK 2026-12-17
    ("POST", "/api/profiles/{pid}/prep/{prep_id}/items"): (USER, "viewer"), ("PUT", "/api/profiles/{pid}/prep/{prep_id}/items/{iid}"): (USER, "viewer"),   # shared items: need(…, "editor") inside
    ("DELETE", "/api/profiles/{pid}/prep/{prep_id}/items/{iid}"): (USER, "viewer"),
    ("GET", "/api/profiles/{pid}/prep/{prep_id}/candidates"): (USER, "viewer"),   # visit prep (#1668, visit-prep 6): what may be pulled in since the last visit  # owner OK 2026-12-17
    ("GET", "/api/profiles/{pid}/prep/{prep_id}/match"): (USER, "viewer"), ("POST", "/api/profiles/{pid}/prep/{prep_id}/carry"): (USER, "viewer"),   # visit prep (#1668, visit-prep 7): the visits offered; carry (shared items: need(…, "editor") inside)  # owner OK 2026-12-17
    ("GET", "/api/profiles/{pid}/emergency"): (USER, "viewer"), ("POST", "/api/profiles/{pid}/emergency/pdf"): (USER, "viewer"),   # #1126
    ("POST", "/api/profiles/{pid}/emergency/image"): (USER, "viewer"),
    ("POST", "/api/profiles/{pid}/emergency/preview"): (USER, "viewer"), ("PUT", "/api/profiles/{pid}/emergency"): (USER, "editor"),   # #1162
    ("PUT", "/api/profiles/{pid}/keydocs"): (USER, "editor"), ("DELETE", "/api/profiles/{pid}/keydocs/{event}"): (USER, "editor"),   # #1135
    ("DELETE", "/api/profiles/{pid}/members/{uid}"): (USER, "owner"),  # anyone may remove themself (leave)
    # editors
    ("GET", "/api/profiles/{pid}/export"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/uploads"): (USER, "editor"), ("PUT", "/api/profiles/{pid}/uploads/{upload_id}/files"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/uploads/{upload_id}/finish"): (USER, "editor"),
    ("GET", "/api/profiles/{pid}/uploads/{upload_id}"): (USER, "editor"),
    ("DELETE", "/api/profiles/{pid}/uploads/{upload_id}"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/uploads/{upload_id}/import"): (USER, "editor"),
    ("GET", "/api/profiles/{pid}/jobs"): (USER, "editor"), ("GET", "/api/profiles/{pid}/jobs/{jid}"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/jobs/{jid}/confirm"): (USER, "editor"), ("POST", "/api/profiles/{pid}/jobs/{jid}/discard"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/jobs/{jid}/reread"): (USER, "editor"),   # (#1199)
    ("POST", "/api/profiles/{pid}/documents/{doc}/read-results"): (USER, "editor"),   # (#1672)
    ("POST", "/api/profiles/{pid}/documents/add"): (USER, "editor"),   # documents 2 (#1400)
    ("DELETE", "/api/profiles/{pid}/documents/{doc}"): (USER, "editor"),   # documents 2 (#1400)
    ("PUT", "/api/profiles/{pid}/documents/{doc}/details"): (USER, "editor"),   # documents 3 (#1401): a document's catalogue
    ("POST", "/api/profiles/{pid}/documents/bulk"): (USER, "editor"),   # documents 3 (#1401): several documents at once
    ("GET", "/api/profiles/{pid}/doc-tags"): (USER, "viewer"),   # documents 3 (#1401): the profile's document tags
    ("POST", "/api/profiles/{pid}/doc-tags"): (USER, "editor"), ("PUT", "/api/profiles/{pid}/doc-tags/{tid}"): (USER, "editor"),
    ("DELETE", "/api/profiles/{pid}/doc-tags/{tid}"): (USER, "editor"), ("POST", "/api/profiles/{pid}/doc-tags/{tid}/restore"): (USER, "editor"),
    ("GET", "/api/profiles/{pid}/doc-rules"): (USER, "viewer"),   # documents 4 (#1402): the profile's document rules
    ("POST", "/api/profiles/{pid}/doc-rules"): (USER, "editor"), ("PUT", "/api/profiles/{pid}/doc-rules/{rid}"): (USER, "editor"),
    ("DELETE", "/api/profiles/{pid}/doc-rules/{rid}"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/doc-rules/{rid}/apply"): (USER, "editor"), ("POST", "/api/profiles/{pid}/doc-rules/{rid}/undo"): (USER, "editor"),
    ("PUT", "/api/profiles/{pid}/doc-views"): (USER, "viewer"),   # documents 5 (#1402): an account's own saved views of the profile's documents  # owner OK 2026-12-18
    ("POST", "/api/profiles/{pid}/documents/{doc}/links"): (USER, "editor"),   # documents 3b (#1766): a document linked to a record
    ("DELETE", "/api/profiles/{pid}/documents/{doc}/links/{rec_hash}"): (USER, "editor"),   # documents 3b (#1766): and unlinked
    ("GET", "/api/profiles/{pid}/doc-zip"): (USER, "viewer"),   # documents 3 (#1401): several documents as one zip
    ("POST", "/api/profiles/{pid}/jobs/{jid}/scan"): (USER, "editor"),   # (#1672) a scanned read's decisions
    ("GET", "/api/profiles/{pid}/jobs/{jid}/scan/page/{n}"): (USER, "editor"),   # (#1672) a page's sealed picture
    ("GET", "/api/profiles/{pid}/look"): (USER, "editor"), ("GET", "/api/profiles/{pid}/look/count"): (USER, "editor"),   # Waiting for you (#1648)
    ("POST", "/api/profiles/{pid}/look/marks"): (USER, "editor"), ("DELETE", "/api/profiles/{pid}/look/marks/{mid}"): (USER, "editor"),   # Waiting for you's answers (needs-a-look 2, #1671)  # owner OK 2026-12-18
    ("POST", "/api/profiles/{pid}/look/dates"): (USER, "editor"), ("POST", "/api/profiles/{pid}/edits/result-day"): (USER, "editor"),   # a result's date fixed (needs-a-look 8, #1671)  # owner OK 2026-12-22
    ("POST", "/api/profiles/{pid}/look/units"): (USER, "editor"), ("DELETE", "/api/profiles/{pid}/look/units/{cid}"): (USER, "editor"),   # unit choices (needs-a-look 4, #1648)  # owner OK 2026-12-18
    ("POST", "/api/profiles/{pid}/imports/{iid}/undo"): (USER, "editor"), ("PUT", "/api/profiles/{pid}/imports/{iid}/name"): (USER, "editor"),
    ("GET", "/api/profiles/{pid}/edits"): (USER, "editor"), ("POST", "/api/profiles/{pid}/edits"): (USER, "editor"),
    ("DELETE", "/api/profiles/{pid}/edits/{edit_id}"): (USER, "editor"), ("GET", "/api/profiles/{pid}/edits/similar"): (USER, "editor"),
    ("GET", "/api/profiles/{pid}/labmaps"): (USER, "viewer"), ("POST", "/api/profiles/{pid}/labmaps"): (USER, "editor"),   # (#1097)
    ("PATCH", "/api/profiles/{pid}/labmaps/{mid}"): (USER, "editor"), ("DELETE", "/api/profiles/{pid}/labmaps/{mid}"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/labmaps/undo/{cid}"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/same"): (USER, "editor"), ("DELETE", "/api/profiles/{pid}/same/{rid}"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/manual"): (USER, "editor"), ("PUT", "/api/profiles/{pid}/costs/mark"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/costs/plans"): (USER, "editor"), ("PUT", "/api/profiles/{pid}/costs/plans/{eid}"): (USER, "editor"),   # (#1127)
    ("DELETE", "/api/profiles/{pid}/costs/plans/{eid}"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/costs/bills"): (USER, "editor"), ("PUT", "/api/profiles/{pid}/costs/bills/{eid}"): (USER, "editor"),   # (#1128)
    ("DELETE", "/api/profiles/{pid}/costs/bills/{eid}"): (USER, "editor"),
    ("GET", "/api/profiles/{pid}/costs/tax-report"): (USER, "viewer"),   # (#1136) nothing a viewer can't open on Costs
    ("POST", "/api/profiles/{pid}/journal"): (USER, "editor"), ("PUT", "/api/profiles/{pid}/journal/{jid}"): (USER, "editor"),
    ("DELETE", "/api/profiles/{pid}/journal/{jid}"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/journal/group"): (USER, "editor"), ("PUT", "/api/profiles/{pid}/journal/photos"): (USER, "editor"),   # #161
    ("PUT", "/api/profiles/{pid}/journal/spots/{sid}"): (USER, "editor"), ("POST", "/api/profiles/{pid}/journal/spots/{sid}/merge"): (USER, "editor"),
    ("DELETE", "/api/profiles/{pid}/journal/spots/photos/{photo_id}"): (USER, "editor"),   # spots (#1139)

    ("POST", "/api/profiles/{pid}/medications/reminders"): (USER, "editor"),   # medication reminders (#162)
    ("PUT", "/api/profiles/{pid}/medications/reminders/{rid}"): (USER, "editor"),
    ("PATCH", "/api/profiles/{pid}/medications/reminders/{rid}"): (USER, "editor"),
    ("DELETE", "/api/profiles/{pid}/medications/reminders/{rid}"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/medications/doses"): (USER, "editor"),      # the medication log (#235)
    ("POST", "/api/profiles/{pid}/insurance"): (USER, "editor"), ("PUT", "/api/profiles/{pid}/insurance/{iid}"): (USER, "editor"),   # #1137
    ("DELETE", "/api/profiles/{pid}/insurance/{iid}"): (USER, "editor"), ("PUT", "/api/profiles/{pid}/insurance/{iid}/{side}"): (USER, "editor"),
    ("DELETE", "/api/profiles/{pid}/insurance/{iid}/{side}"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/insurance/read"): (USER, "editor"), ("GET", "/api/profiles/{pid}/insurance/suggestions"): (USER, "editor"),   # #1168
    ("PUT", "/api/profiles/{pid}/medications/doses/{did}"): (USER, "editor"),
    ("DELETE", "/api/profiles/{pid}/medications/doses/{did}"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/medications/own"): (USER, "editor"),        # your own medications and changes (#1091)
    ("PUT", "/api/profiles/{pid}/medications/own/{eid}"): (USER, "editor"),
    ("DELETE", "/api/profiles/{pid}/medications/own/{eid}"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/followups"): (USER, "editor"), ("PUT", "/api/profiles/{pid}/followups/{fid}"): (USER, "editor"),   # (#1138)
    ("DELETE", "/api/profiles/{pid}/followups/{fid}"): (USER, "editor"), ("PATCH", "/api/profiles/{pid}/followups/{fid}"): (USER, "editor"),   # (#1563: done alone)
    ("PUT", "/api/profiles/{pid}/prep/{prep_id}"): (USER, "editor"), ("DELETE", "/api/profiles/{pid}/prep/{prep_id}"): (USER, "editor"),   # visit prep (#1668): moved or removed  # owner OK 2026-12-17
    ("POST", "/api/profiles/{pid}/prep/{prep_id}/items/{iid}/followup"): (USER, "editor"),   # visit prep (#1668, visit-prep 7): a follow-up made from an item  # owner OK 2026-12-17
    # (#1259) what's new on Latest: each person's own marker on a profile they can see, viewers too
    ("GET", "/api/profiles/{pid}/latest/seen"): (USER, "viewer"), ("PUT", "/api/profiles/{pid}/latest/seen"): (USER, "viewer"),
    # (#1670, whats-new 1) what's new since the last import: what others' imports brought, and each person's own marker, viewers too  # owner OK 2026-12-18
    ("GET", "/api/profiles/{pid}/news"): (USER, "viewer"), ("GET", "/api/profiles/{pid}/news/import/{iid}"): (USER, "viewer"),
    ("PUT", "/api/profiles/{pid}/news/seen"): (USER, "viewer"),
    ("GET", "/api/diagnostic"): (USER, None),   # the diagnostic report (#1118)
    ("GET", "/api/profiles/{pid}/requests"): (USER, "viewer"), ("POST", "/api/profiles/{pid}/requests"): (USER, "editor"),   # (#1133)
    ("PUT", "/api/profiles/{pid}/requests/{rid}"): (USER, "editor"), ("DELETE", "/api/profiles/{pid}/requests/{rid}"): (USER, "editor"),
    ("PUT", "/api/profiles/{pid}/requests/{rid}/import"): (USER, "editor"),
    ("GET", "/api/profiles/{pid}/appeals"): (USER, "viewer"), ("POST", "/api/profiles/{pid}/appeals"): (USER, "editor"),   # (#1673, claim appeals 1)  # owner OK 2026-12-18
    ("PUT", "/api/profiles/{pid}/appeals/{aid}"): (USER, "editor"), ("DELETE", "/api/profiles/{pid}/appeals/{aid}"): (USER, "editor"),
    ("PUT", "/api/profiles/{pid}/appeals/{aid}/show"): (USER, "viewer"),   # (#1673, claim appeals 2) each person's own feed choice  # owner OK 2026-12-18
    ("PUT", "/api/profiles/{pid}/medications/listed"): (USER, "editor"), ("PUT", "/api/profiles/{pid}/medications/hidden"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/medications/stopped"): (USER, "editor"),    # stopped taking, started again, undo (#1161)
    ("POST", "/api/profiles/{pid}/medications/again"): (USER, "editor"), ("PUT", "/api/profiles/{pid}/medications/taking"): (USER, "editor"),
    ("PUT", "/api/profiles/{pid}/medications/supply"): (USER, "editor"),      # its numbers set (refill 4, #1667)  # owner OK 2026-12-18
    ("POST", "/api/profiles/{pid}/medications/supply/counts"): (USER, "editor"),   # a count noted and removed  # owner OK 2026-12-18
    ("DELETE", "/api/profiles/{pid}/medications/supply/counts/{i}"): (USER, "editor"),   # owner OK 2026-12-18
    ("POST", "/api/profiles/{pid}/family/own"): (USER, "editor"),             # family history of your own (#1134)
    ("PUT", "/api/profiles/{pid}/family/own/{eid}"): (USER, "editor"),
    ("DELETE", "/api/profiles/{pid}/family/own/{eid}"): (USER, "editor"), ("PUT", "/api/profiles/{pid}/family/hidden"): (USER, "editor"),
    ("PUT", "/api/profiles/{pid}/person"): (USER, "editor"), ("POST", "/api/profiles/{pid}/person/heights"): (USER, "editor"),
    ("DELETE", "/api/profiles/{pid}/person/heights/{day}"): (USER, "editor"),
    ("GET", "/api/profiles/{pid}/watch/receiver"): (USER, "editor"),
    ("GET", "/api/profiles/{pid}/cycle"): (USER, "editor"),           # cycle tracking, opt-in (#183): not viewers
    ("POST", "/api/profiles/{pid}/watch/receiver/rotate"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/shl/inspect"): (USER, "editor"), ("POST", "/api/profiles/{pid}/shl/import"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/connect/start"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/connections/{cid}/sync"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/connections/{cid}/reconnect"): (USER, "editor"),
    ("PATCH", "/api/profiles/{pid}/connections/{cid}"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/connections/{cid}/remove"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/connections/{cid}/attachments/{sid}/fetch"): (USER, "editor"),
    ("POST", "/api/profiles/{pid}/connections/{cid}/disconnect"): (USER, "editor"),
    # owners
    ("DELETE", "/api/profiles/{pid}"): (USER, "owner"), ("PATCH", "/api/profiles/{pid}"): (USER, "owner"),
    ("PUT", "/api/profiles/{pid}/members"): (USER, "owner"), ("GET", "/api/profiles/{pid}/activity"): (USER, "owner"),
    ("GET", "/api/profiles/{pid}/links"): (USER, "owner"), ("POST", "/api/profiles/{pid}/links"): (USER, "owner"),
    ("DELETE", "/api/profiles/{pid}/links/{lid}"): (USER, "owner"),
    ("PUT", "/api/profiles/{pid}/cycle"): (USER, "owner"), ("POST", "/api/profiles/{pid}/cycle/delete"): (USER, "owner"),   # (#183)
    # admins: accounts and the install, never a profile's records
    ("GET", "/api/users"): (ADMIN, None), ("POST", "/api/users"): (ADMIN, None), ("PATCH", "/api/users/{uid}"): (ADMIN, None),
    ("DELETE", "/api/users/{uid}"): (ADMIN, None), ("GET", "/api/activity"): (ADMIN, None),
    ("GET", "/api/ownerless"): (ADMIN, None), ("POST", "/api/ownerless/{pid}/owner"): (ADMIN, None),
    ("GET", "/api/security/notice"): (ADMIN, None), ("POST", "/api/security/notice/dismiss"): (ADMIN, None),
    ("GET", "/api/settings"): (ADMIN, None), ("PATCH", "/api/settings"): (ADMIN, None),
    ("GET", "/api/settings/install"): (ADMIN, None), ("PUT", "/api/settings/install/{key}"): (ADMIN, None),
    ("POST", "/api/settings/install/reset"): (ADMIN, None),
    ("POST", "/api/settings/install/{key}/effects"): (ADMIN, None), ("GET", "/api/settings/host"): (ADMIN, None),   # General → Host (#1000)
    ("GET", "/api/settings/phone"): (ADMIN, None),   # General → Phone receiver (#1003)
    ("GET", "/api/settings/install/backups-logging"): (ADMIN, None),   # General → Backups and logging (#1002)
    ("GET", "/api/settings/install/about"): (ADMIN, None),   # Install → About (#1004)
    ("GET", "/api/settings/install/demo"): (ADMIN, None), ("POST", "/api/settings/install/demo"): (ADMIN, None),   # General → Demo profile (#1101)
    ("DELETE", "/api/settings/install/demo"): (ADMIN, "owner"),   # (#1474) its owner, as deleting any profile
    ("GET", "/api/settings/install/restart"): (ADMIN, None), ("PUT", "/api/settings/install/restart/values"): (ADMIN, None),   # the settings that need a restart (#1121, #1173)
    ("POST", "/api/settings/install/restart"): (ADMIN, None),
    ("PUT", "/api/outside/proxy-password"): (ADMIN, None),   # (#1159) the outbound proxy's password, write-only
    ("POST", "/api/outside/test"): (ADMIN, None), ("POST", "/api/outside/clear"): (ADMIN, None),   # (#1167) Test a host; clear the history
    ("GET", "/api/outside/log"): (USER, None),   # (#1167) recent contacts: each person's own profiles' entries, as /api/outside
    ("GET", "/api/settings/install/instance"): (ADMIN, None), ("PUT", "/api/settings/install/defaults/{key}"): (ADMIN, None),   # General → This server (#1159)
    ("POST", "/api/settings/install/updates/check"): (ADMIN, None),
    ("POST", "/api/settings/install/updates/seen"): (ADMIN, None),   # (#1597) "Updated to X.Y.Z" read: not shown again until the next version
    # (#1598) one-click update: every one an admin's; apply and cancel the fresh check too
    ("GET", "/api/settings/install/updates/oneclick"): (ADMIN, None), ("POST", "/api/settings/install/updates/apply"): (ADMIN, None),
    ("POST", "/api/settings/install/updates/cancel"): (ADMIN, None), ("GET", "/api/settings/install/updates/run"): (ADMIN, None),
    ("POST", "/api/settings/install/taken/seen"): (ADMIN, None),   # General's word on what was taken from the environment (#1158)
    # General -> Text recognition (#1129): the pass, a language imported, downloaded or removed; and a document's text and
    # the search of documents' text, as the records are
    ("GET", "/api/settings/install/ocr"): (ADMIN, None), ("PUT", "/api/settings/install/ocr/languages/{name}"): (ADMIN, None),
    ("POST", "/api/settings/install/ocr/download"): (ADMIN, None), ("DELETE", "/api/settings/install/ocr/languages/{code}"): (ADMIN, None),
    ("GET", "/api/profiles/{pid}/document-text/{doc}"): (USER, "viewer"), ("POST", "/api/profiles/{pid}/documents/search"): (USER, "viewer"),
    ("GET", "/api/labmaps"): (ADMIN, None), ("PATCH", "/api/labmaps/{mid}"): (ADMIN, "viewer"), ("DELETE", "/api/labmaps/{mid}"): (ADMIN, "viewer"),
    ("POST", "/api/labmaps/undo/{cid}"): (ADMIN, "viewer"),   # (#1114: from a profile's card, ?profile= one the admin sees; PATCH and DELETE with it too)
    ("GET", "/api/connect/sources"): (ADMIN, None), ("POST", "/api/connect/sources"): (ADMIN, None),
    ("PATCH", "/api/connect/sources/{cid}"): (ADMIN, None), ("DELETE", "/api/connect/sources/{cid}"): (ADMIN, None),
    ("POST", "/api/connect/sources/{cid}/test"): (ADMIN, None),
    ("GET", "/api/backups"): (ADMIN, None), ("POST", "/api/backups"): (ADMIN, None), ("POST", "/api/backups/check"): (ADMIN, None),
    ("PUT", "/api/backups/schedule"): (ADMIN, None), ("DELETE", "/api/backups/replaced/{name}"): (ADMIN, None),   # (#595)
    # off-site copies (#156, off-site 4)  # owner OK 2026-12-18
    ("GET", "/api/offsite"): (ADMIN, None), ("POST", "/api/offsite/test"): (ADMIN, None), ("PUT", "/api/offsite"): (ADMIN, None),
    ("PUT", "/api/offsite/policy"): (ADMIN, None), ("POST", "/api/offsite/phrase"): (ADMIN, None),
    ("POST", "/api/offsite/phrase/confirm"): (ADMIN, None), ("POST", "/api/offsite/send"): (ADMIN, None),
    ("POST", "/api/offsite/check"): (ADMIN, None), ("POST", "/api/offsite/fetch"): (ADMIN, None),
    ("DELETE", "/api/offsite/copies/{name}"): (ADMIN, None), ("POST", "/api/offsite/off"): (ADMIN, None),
    # the provider directory's lists, read by the server when an admin asks (#992): not under /api/directory, anyone's
    ("GET", "/api/provider-directory"): (ADMIN, None), ("POST", "/api/provider-directory/update"): (ADMIN, None),
}
RANK = {"viewer": 1, "editor": 2, "owner": 3}


def api_routes():
    """Every API route of the app, routers included in it too."""
    def walk(rs):
        for r in rs:
            if hasattr(r, "original_router"):   # FastAPI keeps an included router as one entry
                yield from walk(r.original_router.routes)
            else:
                yield r
    return [r for r in walk(main.app.routes) if isinstance(r, APIRoute) and r.path.startswith("/api/")]


def gate_of(route):
    names, todo = set(), list(route.dependant.dependencies)
    while todo:
        d = todo.pop()
        names.add(getattr(d.call, "__name__", ""))
        todo.extend(d.dependencies)
    for g in (ADMIN, USER, SETTLED, ANY):
        if g in names:
            return g
    return NONE


def roles_checked(fn):
    """The roles fn's need() calls name (also need passed to run_in_threadpool), and "viewer" for main._document."""
    out = set()
    for c in ast.walk(ast.parse(textwrap.dedent(inspect.getsource(fn)))):
        if not isinstance(c, ast.Call):
            continue
        name = getattr(c.func, "id", None) or getattr(c.func, "attr", None)
        args = [a for a in c.args if isinstance(a, ast.Constant) and a.value in RANK]
        if name == "need" or (name == "run_in_threadpool" and c.args and getattr(c.args[0], "id", "") == "need"):
            out.update(a.value for a in args)
        if name == "_document":
            out.update(roles_checked(main._document))
    return out


class Routes(unittest.TestCase):
    def test_every_route_is_listed_with_what_it_needs(self):
        seen = {}
        for r in api_routes():
            for m in r.methods - {"HEAD"} or {"HEAD"}:
                roles = roles_checked(r.endpoint)
                seen[(m, r.path)] = (gate_of(r), min(roles, key=RANK.get) if roles else None)
        self.assertEqual(set(seen) - set(ROUTES), set(), "new routes: add them to ROUTES and the review's access table")
        self.assertEqual(set(ROUTES) - set(seen), set(), "routes listed here that no longer exist")
        for k, want in ROUTES.items():
            self.assertEqual(seen[k], want, k)

    def test_every_profile_route_checks_the_role(self):
        for (m, path), (gate, role) in ROUTES.items():
            if "{pid}" in path and path != "/api/profiles/{pid}/calendar.ics" and not path.startswith("/api/ownerless"):
                self.assertIsNotNone(role, (m, path))

    def test_need_hides_a_profile_not_shared(self):
        src = inspect.getsource(main.need)
        self.assertIn('raise HTTPException(404, "No such profile.")', src)


# ---------------------------------------------------------------- who can reach what, for real

def client():
    return TestClient(main.app, base_url="http://testserver")


CTX = None


def setUpModule():   # the app's start-up once (database, key, pepper), for every test here
    global CTX
    CTX = client().__enter__()


def tearDownModule():
    CTX.__exit__(None, None, None)


class Reach(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db = dbm.connect()
        cls.uid = {n: accounts.create(db, n, password=pw, is_admin=(n == "ada"))[0] for n, pw in PW.items()}
        cls.pid = prof.create_profile(db, "Olive Example (fictional)", owner_id=cls.uid["olive"])
        for who, role in (("eddie", "editor"), ("vera", "viewer")):
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (cls.uid[who], cls.pid, role))
        with dbm.transaction(db):
            records.store(db, cls.pid, DATA, "dataset")
        db.close()
        cls.c = {}
        for n in PW:
            c = client()
            r = c.post("/api/login", json={"username": n, "password": PW[n]}, headers=H)
            assert r.status_code == 200, r.text
            cls.c[n] = c
        db = dbm.connect()   # the admin's second factor, after signing in (main.admin needs one with several accounts)
        db.execute("UPDATE users SET totp_secret=? WHERE id=?", (crypto.enc("JBSWY3DPEHPK3PXP"), cls.uid["ada"]))
        db.close()

    def status(self, who, path, method="GET", **kw):
        r = (self.c[who] if who else client()).request(method, path, headers=H, **kw)
        return r

    def test_the_access_table(self):
        p = f"/api/profiles/{self.pid}"
        ok = (200, 204)
        V = {"olive": ok, "eddie": ok, "vera": ok, "stan": (404,), "ada": (404,), None: (401,)}
        E = {**V, "vera": (403,)}
        O = {**E, "eddie": (403,)}
        A = {"olive": (403,), "eddie": (403,), "vera": (403,), "stan": (403,), "ada": ok, None: (401,)}
        U = {"olive": ok, "eddie": ok, "vera": ok, "stan": ok, "ada": ok, None: (401,)}
        table = [
            (V, [p + "/data", p + "/details?ids=1", p + "/watch", p + "/members", p + "/imports", p + "/settings", p + "/settings/sections",
                p + "/connections", p + "/connections/warnings", p + "/calendar", p + "/journal", p + "/summary", p + "/person",
                p + "/latest/seen", p + "/visit-workouts", p + "/documents"]),
            (E, [p + "/export", p + "/jobs", p + "/edits", p + "/watch/receiver", p + "/cycle", p + "/condition-presets",
                p + "/look", p + "/look/count"]),
            (O, [p + "/activity", p + "/links"]),
            (A, ["/api/users", "/api/activity", "/api/ownerless", "/api/security/notice", "/api/settings", "/api/settings/install",
                "/api/labmaps", "/api/connect/sources", "/api/backups", "/api/offsite", "/api/provider-directory",
                "/api/diagnostic?errors=1", "/api/settings/install/updates/oneclick", "/api/settings/install/updates/run"]),
            (U, ["/api/me", "/api/outside", "/api/directory", "/api/lab-names", "/api/lab-test-pages", "/api/uploads/limits", "/api/import/templates/lab-results.csv", "/api/settings/user",
                "/api/diagnostic", "/api/explanations", "/api/household"]),
        ]
        for rule, paths in table:
            for path in paths:
                for who, want in rule.items():
                    r = self.status(who, path)
                    self.assertIn(r.status_code, want, f"{who or 'no session'} {path}: {r.status_code} {r.text[:200]}")
                    if r.status_code in ok:   # never kept by a browser or proxy (ASVS 8.1.1)
                        self.assertEqual(r.headers.get("cache-control"), "no-store", path)
        # a viewer sees no other profile's outside contacts, and no admin's view of the install
        j = self.status("vera", "/api/outside").json()
        self.assertFalse(j["admin"])
        self.assertEqual(j["sources"], [])

    def test_adding_and_deleting_documents_is_an_editors(self):   # documents 2 (#1400): a viewer 403, a stranger 404, no session 401
        db = dbm.connect()
        up = uploads.create(db, self.pid, self.uid["olive"])
        uploads.add_file(db, self.pid, up, "a.pdf", io.BytesIO(b"%PDF-1.4\n"))
        uploads.finish(db, self.pid, up)
        db.close()
        for who, want in (("vera", 403), ("stan", 404), ("ada", 404), (None, 401)):
            r = self.status(who, f"/api/profiles/{self.pid}/documents/add", "POST", json={"upload": up, "files": ["a.pdf"]})
            self.assertEqual(r.status_code, want, f"{who}: {r.text[:200]}")
        for who, want in (("vera", 403), ("stan", 404), ("ada", 404), (None, 401)):   # the role asked before the document
            r = self.status(who, f"/api/profiles/{self.pid}/documents/no-such-document", "DELETE")
            self.assertEqual(r.status_code, want, f"{who}: {r.text[:200]}")

    def test_a_documents_details_are_an_editors(self):   # documents 3 (#1401): a viewer 403, a stranger 404, no session 401
        for who, want in (("vera", 403), ("stan", 404), ("ada", 404), (None, 401)):   # the role asked before the document
            r = self.status(who, f"/api/profiles/{self.pid}/documents/no-such-document/details", "PUT", json={"note": "n"})
            self.assertEqual(r.status_code, want, f"{who}: {r.text[:200]}")
        r = self.status("eddie", f"/api/profiles/{self.pid}/documents/no-such-document/details", "PUT", json={"note": "n"})
        self.assertEqual((r.status_code, r.json()["detail"]), (404, "There's no such document in this profile's records."))

    def test_linking_a_document_is_an_editors(self):   # documents 3b (#1766): a viewer 403, a stranger 404, no session 401
        base = f"/api/profiles/{self.pid}/documents/no-such-document/links"
        for who, want in (("vera", 403), ("stan", 404), ("ada", 404), (None, 401)):   # the role asked before the document
            r = self.status(who, base, "POST", json={"rec": {"type": "followup", "id": 1}})
            self.assertEqual(r.status_code, want, f"{who}: {r.text[:200]}")
            r = self.status(who, base + "/" + "0" * 32, "DELETE")
            self.assertEqual(r.status_code, want, f"{who}: {r.text[:200]}")
        r = self.status("eddie", base, "POST", json={"rec": {"type": "followup", "id": 1}})
        self.assertEqual((r.status_code, r.json()["detail"]), (404, "There's no such document in this profile's records."))
        r = self.status("eddie", base + "/not-a-hash", "DELETE")
        self.assertEqual((r.status_code, r.json()["detail"]), (404, "That link isn't one of this document's."))

    def test_document_rules_an_editors_and_read_by_a_viewer(self):   # documents 4 (#1402): an admin not shared 404, as anyone's
        base = f"/api/profiles/{self.pid}/doc-rules"
        for who, want in (("olive", 200), ("eddie", 200), ("vera", 200), ("stan", 404), ("ada", 404), (None, 401)):
            self.assertEqual(self.status(who, base).status_code, want, who)
        def writes(rid):
            return [("POST", base, {"words": "fictional", "kind": "letter"}), ("PUT", f"{base}/{rid}", {"on": False}),
                    ("DELETE", f"{base}/{rid}", None), ("POST", f"{base}/{rid}/apply", {"dry": True}),
                    ("POST", f"{base}/{rid}/undo", {"undo": {"rule": rid, "apply": "0" * 16, "sig": "0"}})]
        for who, want in (("vera", 403), ("stan", 404), ("ada", 404), (None, 401)):   # the role asked before the rule
            for method, path, body in writes(1):
                r = self.status(who, path, method, **({"json": body} if body is not None else {}))
                self.assertEqual(r.status_code, want, f"{who} {method} {path}: {r.text[:200]}")
        for method, path, body in writes(999_999)[1:]:   # an editor: a rule this profile hasn't, in words
            r = self.status("eddie", path, method, **({"json": body} if body is not None else {}))
            self.assertEqual((r.status_code, r.json()["detail"]), (404, "That rule isn't one of this profile's."), (method, path))

    def test_saved_document_views_are_each_accounts_own(self):   # documents 5 (#1402): anyone the profile is shared with saves their own; an admin not shared 404
        url = f"/api/profiles/{self.pid}/doc-views"
        for who, want in (("olive", 200), ("eddie", 200), ("vera", 200), ("stan", 404), ("ada", 404), (None, 401)):
            r = self.status(who, url, "PUT", json={"value": []})
            self.assertEqual(r.status_code, want, f"{who}: {r.text[:200]}")

    def test_visit_prep_a_viewers_own_and_an_editors_shared(self):   # visit-prep 3 (#1668): another's own item is a 404 to everyone
        p = f"/api/profiles/{self.pid}/prep"
        for who, want in (("olive", 200), ("eddie", 200), ("vera", 200), ("stan", 404), ("ada", 404), (None, 401)):
            r = self.status(who, p)
            self.assertEqual(r.status_code, want, who)
            if want == 200:
                self.assertEqual(r.headers.get("cache-control"), "no-store")
        r = self.status("vera", p + "/general/items", "POST", json={"kind": "question", "text": "A viewer's own (fictional)"})
        self.assertEqual(r.status_code, 201, r.text)
        iid = r.json()["id"]
        self.assertEqual(self.status("vera", p + "/general/items", "POST", json={"kind": "question", "text": "x", "private": False}).status_code, 403)
        for who, want in (("olive", 404), ("eddie", 404), ("stan", 404), (None, 401)):
            self.assertEqual(self.status(who, f"{p}/general/items/{iid}", "PUT", json={"state": "asked"}).status_code, want, who)
        u = DATA["upcoming"][0]
        r = self.status("vera", p, "POST", json={"appt_ident": f"upcoming|{u['t']}|{u['title']}|{u['where']}"})
        self.assertEqual(r.status_code, 201, r.text)
        prep = r.json()["id"]
        self.assertEqual(self.status("vera", f"{p}/{prep}", "DELETE").status_code, 403)
        self.assertEqual(self.status("eddie", f"{p}/{prep}", "DELETE").status_code, 200)
        self.assertEqual(self.status("vera", f"{p}/general/items/{iid}", "DELETE").status_code, 200)

    def test_visit_prep_candidates_are_a_members_read(self):   # visit-prep 6 (#1668): what may be pulled in, a member's read
        p = f"/api/profiles/{self.pid}/prep/general/candidates"
        for who, want in (("olive", 200), ("eddie", 200), ("vera", 200), ("stan", 404), ("ada", 404), (None, 401)):
            r = self.status(who, p)
            self.assertEqual(r.status_code, want, f"{who}: {r.text[:200]}")
            if want == 200:
                self.assertEqual(r.headers.get("cache-control"), "no-store")

    def test_whats_new_is_each_members_read_and_own_marker(self):   # whats-new 1 (#1670): viewers too; no one else
        p = f"/api/profiles/{self.pid}/news"
        db = dbm.connect()
        try:
            iid = db.execute("SELECT MAX(id) FROM imports WHERE profile_id=?", (self.pid,)).fetchone()[0]
        finally:
            db.close()
        for who, want in (("olive", 200), ("eddie", 200), ("vera", 200), ("stan", 404), ("ada", 404), (None, 401)):
            for path, method, kw in ((p, "GET", {}), (f"{p}/import/{iid}", "GET", {}), (p + "/seen", "PUT", {"json": {"import": 0}})):
                r = self.status(who, path, method, **kw)
                self.assertEqual(r.status_code, want, f"{who} {method} {path}: {r.text[:200]}")
                if want == 404:
                    self.assertEqual(r.json()["detail"], "No such profile.", who)
        r = self.status("olive", f"{p}/import/999999999")
        self.assertEqual((r.status_code, r.json()["detail"]), (404, whats_new.NO_IMPORT))

    def test_visit_prep_after_the_visit_reads_and_writes(self):   # visit-prep 7 (#1668): the offers a member's read
        p = f"/api/profiles/{self.pid}/prep/general"
        for who, want, said in (("olive", 404, visitprep.NO_PREP), ("eddie", 404, visitprep.NO_PREP), ("vera", 404, visitprep.NO_PREP),
                                ("stan", 404, "No such profile."), ("ada", 404, "No such profile."), (None, 401, None)):
            r = self.status(who, p + "/match")
            self.assertEqual(r.status_code, want, f"{who}: {r.text[:200]}")
            if said:
                self.assertEqual(r.json()["detail"], said, who)
        r = self.status("vera", p + "/items", "POST", json={"kind": "question", "text": "Vera's own, not asked (fictional)", "state": "not_asked"})
        self.assertEqual(r.status_code, 201, r.text)
        iid = r.json()["id"]
        u = DATA["upcoming"][0]
        r = self.status("olive", f"/api/profiles/{self.pid}/prep", "POST", json={"appt_ident": f"upcoming|{u['t']}|{u['title']}|{u['where']}"})
        self.assertIn(r.status_code, (200, 201), r.text)
        to = r.json()["id"]
        r = self.status("eddie", p + "/carry", "POST", json={"items": [iid], "to": str(to)})
        self.assertEqual(r.status_code, 404, "vera's own isn't there for an editor")
        r = self.status("vera", p + "/carry", "POST", json={"items": [iid], "to": str(to)})
        self.assertEqual((r.status_code, r.json().get("carried")), (200, 1), r.text)
        self.assertEqual(self.status("olive", f"/api/profiles/{self.pid}/prep/{to}", "DELETE").status_code, 200)
        self.assertEqual(self.status("vera", f"{p}/items/{iid}", "DELETE").status_code, 200)
        r = self.status("eddie", p + "/items", "POST", json={"kind": "question", "text": "Shared, asked (fictional)", "state": "asked", "private": False})
        self.assertEqual(r.status_code, 201, r.text)
        shared = r.json()["id"]
        self.assertEqual(self.status("vera", f"{p}/items/{shared}/followup", "POST", json={"text": "x"}).status_code, 403)
        r = self.status("eddie", f"{p}/items/{shared}/followup", "POST", json={"text": "A follow-up from it (fictional)"})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self.status("eddie", f"/api/profiles/{self.pid}/followups/{r.json()['followup']}", "DELETE").status_code, 200)
        self.assertEqual(self.status("eddie", f"{p}/items/{shared}", "DELETE").status_code, 200)

    def test_medication_supply_read_by_a_member_set_by_an_editor(self):   # refill 4 (#1667): no current medication here
        p = f"/api/profiles/{self.pid}/medications/supply"
        for who, want in (("olive", 200), ("eddie", 200), ("vera", 200), ("stan", 404), ("ada", 404), (None, 401)):
            r = self.status(who, p)
            self.assertEqual(r.status_code, want, f"{who}: {r.text[:200]}")
            if want == 200:
                self.assertEqual((r.json()["estimates"], r.headers["cache-control"]), ([], "no-store"), who)
        for method, path, body in (("PUT", "", {"med": "fictorin", "usual_days": 30, "was": ""}),
                                   ("POST", "/counts", {"med": "fictorin", "day": "2026-11-01", "amount": 1, "unit": "tablets"}),
                                   ("DELETE", "/counts/0", {"med": "fictorin", "was": ""})):
            for who, want in (("olive", 404), ("eddie", 404), ("vera", 403), ("stan", 404), ("ada", 404), (None, 401)):
                r = self.status(who, p + path, method, json=body)
                self.assertEqual(r.status_code, want, f"{who} {method}: {r.text[:200]}")
                if who in ("olive", "eddie"):
                    self.assertEqual(r.json()["detail"], med_supply.NO_MED, "past the role: the medication checked")
                if who in ("stan", "ada"):
                    self.assertEqual(r.json()["detail"], "No such profile.", f"{who} {method}: refused before the medication is looked at")

    def test_settings_install_is_the_admins_alone(self):
        """Settings → Install (#991): the Admin page's groups, now on the Settings page every account opens, so their
        scripts are there for everyone and only the server keeps the install's to its admins. Every route they ask for is
        an admin's, but the person's own: their sign-in (the fresh check), and what any account may read (Find your
        provider's directory, the lab names, outside connections, each its own share for a non-admin). And each one
        that reads refuses an owner, an editor, a viewer and an account with no profile, for real."""
        with open(os.path.join(ROOT, "www", "settings.html"), encoding="utf-8") as f:
            scripts = re.findall(r'<script src="js/([\w-]+\.js)" defer></script>', f.read())
        install = ["admin.js", "admin-sources.js", "admin-backups.js", "admin-offsite.js", "outside.js", "activity.js", "admin-host.js",
                   "gen-security.js", "gen-signin.js", "gen-backups.js", "admin-phone.js", "gen-about.js", "gen-demo.js", "restart.js",
                   "gen-ocr.js", "gen-instance.js", "gen-update.js"]   # General's sections (#998, #1101, #1109, #1121, #1129, #1159; #1173: restart.js; #1598: gen-update.js, owner OK 2026-12-19)
        self.assertEqual([s for s in install if s not in scripts], [], "Install's scripts on the Settings page")
        heads = set()
        for s in install:
            with open(os.path.join(ROOT, "www", "js", s), encoding="utf-8") as f:
                js = f.read()
            heads |= set(re.findall(r'\b(?:call|api)\(\s*["`]([a-z][\w/-]*)', js)) | set(re.findall(r'\bactivityPanel\(\s*"([\w/-]+)"', js))
        own = ("/api/me", "/api/outside", "/api/directory", "/api/lab-names")
        reads = []
        for h in sorted(heads):
            path = "/api/" + h.rstrip("/")
            routes = [k for k in ROUTES if k[1] == path or (h.endswith("/") and k[1].startswith(path + "/"))]
            self.assertTrue(routes, f"{h}: no such route")
            for k in routes:
                if any(k[1] == o or k[1].startswith(o + "/") for o in own):
                    continue
                self.assertEqual(ROUTES[k][0], ADMIN, f"Install asks {h} for {k}, which isn't only an admin's")
                if k[0] == "GET" and "{" not in k[1]:
                    reads.append(k[1])
        self.assertGreaterEqual(len(reads), 8, reads)
        for path in reads:
            for who in ("olive", "eddie", "vera", "stan"):
                self.assertEqual(self.status(who, path).status_code, 403, f"{who} {path}")
            self.assertIn(self.status("ada", path).status_code, (200, 204), path)

    def test_connected_sources_off_refuses_every_route_of_theirs(self):   # #1096
        """With connected sources off (Install → Connected sources' switch, #1153), every connections, sync and directory route is refused
        saying so, to every account (the admin too), once the sign-in's own checks have passed: no session is still 401."""
        theirs = [k for k in ROUTES if re.match(r"/api/(connect/|directory|provider-directory|profiles/\{pid\}/connect)", k[1])]
        from server import routes_connect, routes_directory   # (the routers refused while they're off)
        self.assertEqual(set(theirs), {(m, r.path) for rt in (routes_connect.api, routes_directory.router) for r in rt.routes for m in r.methods})
        fill = {"{pid}": str(self.pid), "{cid}": "1", "{sid}": "1"}
        with given.settings(CONNECTED_SOURCES="0"):
            for m, path in theirs:
                for k, v in fill.items():
                    path = path.replace(k, v)
                for who in ("olive", "eddie", "vera", "stan", "ada", None):
                    r = self.status(who, path, m, **({"json": {}} if m in ("POST", "PATCH") else {}))
                    want = (401, None) if who is None else (404, "Connected sources are turned off on this server.")
                    self.assertEqual((r.status_code, r.json()["detail"] if who else None), want, f"{who} {m} {path}")
            self.assertIs(self.status("vera", "/api/me").json()["connected_sources"], False)
        self.assertIs(self.status("vera", "/api/me").json()["connected_sources"], True)

    def test_a_share_link_or_feed_opens_only_itself(self):
        r = self.status("olive", f"/api/profiles/{self.pid}/links", "POST", json={"sections": ["visits"]})
        self.assertEqual(r.status_code, 200, r.text)
        token = r.json()["path"].split("#", 1)[1]
        r = self.status("vera", f"/api/profiles/{self.pid}/calendar", "POST", json={})
        self.assertEqual(r.status_code, 200, r.text)
        feed = r.json()["path"].split("token=", 1)[1]
        holder = client()
        r = holder.post("/api/share/view", json={"token": token}, headers=H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(set(r.json()) - {"profile", "expires", "from", "to", "sections", "cut"}, {"visits"})   # cut: the long sections cut (#498)
        self.assertNotIn("set-cookie", r.headers)
        for path in (f"/api/profiles/{self.pid}/data", f"/api/profiles/{self.pid}/details?ids=1", f"/api/profiles/{self.pid}/journal", "/api/me",
                     "/api/explanations"):
            self.assertEqual(holder.get(path).status_code, 401)   # the link is no session
        self.assertEqual(holder.get(f"/api/profiles/{self.pid}/calendar.ics", params={"token": token}).status_code, 404)
        self.assertEqual(holder.post("/api/share/view", json={"token": feed}, headers=H).status_code, 404)
        r = holder.get(f"/api/profiles/{self.pid}/calendar.ics", params={"token": feed})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.headers["cache-control"].startswith("private"))
        self.assertEqual(holder.get(f"/api/profiles/{self.pid + 1}/calendar.ics", params={"token": feed}).status_code, 404)
        self.status("vera", f"/api/profiles/{self.pid}/calendar", "DELETE")


# ---------------------------------------------------------------- encryption at rest: every text column

# columns kept in plain text on purpose: ids, hashes, states, names of accounts and profiles (crypto.py), install
# configuration, and the plain metadata of a connected source (accepted: docs/security-review.md, V6)
PLAIN = {
    "activity": {"actor", "action", "ip", "item"},           # item: a document's random id (activity.once)
    "backup_runs": {"kind", "origin", "state", "file", "stage", "message", "result", "created_name"},   # no health data
    "offsite_copies": {"target", "name", "sha256", "key_id", "state"},   # (#156) hashes, a backup's name, a key's id; as backup_runs
    "offsite_runs": {"kind", "origin", "state", "file", "stage", "message", "result", "created_name"},   # (#156) as backup_runs
    "calendar_feeds": {"token_hash", "details", "tz"},
    "connect_pending": {"state_hash", "redirect_uri", "scopes", "token_url", "kinds", "since"},
    "connections": {"source", "issuer", "fhir_base", "credential", "scopes", "state", "cursor", "pending_cursor",
                    "error_kind", "kinds", "since", "attach"},   # source, issuer: the admin's vendor setting (accepted)
    "cost_marks": {"target"}, "devices": {"token_hash"},
    "csv_maps": {"lookup"},   # (#1671) a keyed hash, never words (owner OK 2026-12-18)
    "documents": {"id", "ext", "sha"},   # sha: a keyed hash of a document's bytes (DOC-1, #1400)
    "document_text": {"doc_id", "state", "source", "why", "capped", "langs"},   # (#1129) a document's random id, how it was read
    "doc_catalog": {"key_hash"},   # a keyed hash of the document's event key (DOC-2, #1401)
    "doc_links": {"doc_hash", "rec_hash", "state"},   # keyed hashes, and linked/unlinked (DOC-2, #1401)
    "edits": {"target", "action", "other"}, "events": {"key_hash"}, "import_undos": {"by_name"},
    "imports": {"origin", "format"}, "jobs": {"state", "stage", "importer", "keep", "same"},
    "journal": {"created_name", "changed_name"}, "journal_photos": {"file", "type"}, "med_reminders": {"created_name", "changed_name"},
    "med_doses": {"created_name", "changed_name"},   # #161: a random file name, jpeg/png/webp
    "med_entries": {"created_name", "changed_name"},   # #1091
    "family_entries": {"created_name", "changed_name"},   # #1134
    "cost_plans": {"created_name", "changed_name"}, "cost_bills": {"created_name", "changed_name"},   # #1127, #1128: as med_entries'
    "insurance_plans": {"front", "front_type", "back", "back_type", "created_name", "changed_name"},   # #1137: random file names, jpeg/png/webp
    "followups": {"created_name", "changed_name"},   # #1138
    "visit_preps": {"created_name", "changed_name"}, "visit_prep_items": {"created_name", "changed_name"},   # visit-prep 2 (#1668): account names, as the journal's (owner OK 2026-12-17)
    "med_supply": {"created_name", "changed_name"},   # refill 3 (#1667): account names, as med_reminders'  # owner OK 2026-12-18
    "records_requests": {"created_name", "changed_name"},   # #1133
    "claim_appeals": {"created_name", "changed_name"},   # #1673: as records_requests'  # owner OK 2026-12-18
    "labmaps": {"lookup", "importer", "created_name", "changed_name"},
    "look_marks": {"kind", "target"},   # (#1671) keyed hashes and a fixed kind, never words (owner OK 2026-12-18)
    "unit_choices": {"lookup"},   # (#1648) a keyed hash, never words (owner OK 2026-12-18)
    "memberships": {"role"}, "meta": {"k", "v"}, "outside_contacts": {"purpose"},
    "passkeys": {"credential_id", "public_key", "rp_id", "name", "transports"},
    "notify_optins": {"kind"}, "notify_sent": {"key", "kind", "state"},   # (#1130) ids, a kind and a state: never a message
    "oidc_identities": {"issuer", "subject"},   # (#1109) the provider's address and its id for the person: looked up by, as a credential id
    "profiles": {"name", "build_mtime", "watch_file", "uid"}, "recovery_codes": {"code_hash"}, "same_results": {"pair"},
    "series": {"key_hash"}, "sessions": {"token_hash", "ip", "agent", "device_hash"}, "settings": {"key", "value"},
    "share_links": {"created_name", "token_hash", "revoked_name"}, "signin_failures": {"ip", "step"},
    "smart_clients": {"name", "vendor", "issuer", "client_id", "auth", "scopes", "discovery"},
    "sync_removed": {"what"}, "sync_skipped": {"ref_hash"}, "upload_files": {"name", "file"}, "uploads": {"state"},
    "update_runs": {"run", "from_version", "to_version", "state", "stage", "backup", "message", "created_name"},   # (#1598) versions, a backup file's name, an account name, the updater's words cleaned: no health data
    "users": {"username", "pw_hash", "webauthn_handle"},
}
# settings kept in settings.value, not sealed: how things look and the install's sync rules, never a record
PLAIN_SETTINGS = {"sync.attachAuto", "sync.attachMaxMB", "sync.attachTypes", "sync.attachBudgetMB", "sync.staleDays", "tabs",
                  "activity.days",   # (#1002) a variable's, plain as every one is (#999)
                  "theme", "tone", "inRange", "guide", "dates.timeZone", "dates.format", "units",
                  "textSize",   # (#1688) how big the text is: a display choice, no one's health
                  "household.left", "household.start",   # (#1669) profile ids an account left off Household, and on or off: no one's health
                  "latest.show",   # (#1259) what Labs → Latest shows: everything, what's new, or the latest draw day
                  "host.publicOrigins",   # General → Host (#1000): addresses the app gives out anyway, never health information
                  "phone.uploadUrl",   # General → Phone receiver (#1003): the same
                  "notify.url",   # General → Notifications (#1130): the install's own server's address (its token is apart, sealed)
                  # Sign-in rules (#1001): how people sign in, numbers and a choice, none about anyone
                  "security.sessionDays", "security.sessionHours", "security.idleMinutes", "security.profiles", "security.passwordMin", "security.cookieSecure",
                  "security.passwordMin2fa", "security.tempPasswordDays", "security.reauthMinutes", "security.triesHere",
                  "security.triesAddress", "security.triesAccount",
                  "directory.weekly",   # on or off (#992)
                  "experimental.connectedSources",   # (#1096) on or off
                  "costs.taxStart",   # (#1136) a month, 1 to 12, for Costs' tax-year report: nothing about anyone's health
                  "ocr.languages", "ocr.downloads",   # (#1129) language codes, and on or off
                  "instance.name", "updates.check",   # (#1159) the server's name (no one's), and on or off
                  "outside.none", "outside.healthLinks", "outside.signIn", "outside.notifications", "outside.directory",
                  "outside.offsite",   # (#156) on or off   # owner OK 2026-12-18
                  "outside.blocked",   # (#1167) switches, and hosts: none is anyone's health   # (#1159) the server's name (no one's), and on or off
                  # (#156) off-site copies: a kind, where they go (an address, region, bucket, folder, user name: never a
                  # sign-in, which the address refuses and is kept apart, sealed), counts, choices and a switch
                  "offsite.kind", "offsite.endpoint", "offsite.region", "offsite.bucket", "offsite.prefix",
                  "offsite.addressing", "offsite.user", "offsite.send", "offsite.keepDaily", "offsite.keepWeekly",
                  "offsite.keepMonthly", "offsite.deletes", "offsite.lockDays", "offsite.check", "offsite.limitKbps",
                  "offsite.escrow"}


class AtRest(unittest.TestCase):
    def test_every_text_column_is_encrypted_or_plain_on_purpose(self):
        db = dbm.connect()
        try:
            sealed = {(t, c) for t, _, c in atrest.FIELDS}
            for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
                for r in db.execute(f"PRAGMA table_info({t})"):
                    if "INT" in (r["type"] or "").upper():
                        continue   # ids, times, counts and flags
                    col = r["name"]
                    self.assertTrue((t, col) in sealed or col in PLAIN.get(t, ()),
                                    f"{t}.{col}: encrypt it (atrest.FIELDS) or list it in PLAIN with why")
                    self.assertFalse((t, col) in sealed and col in PLAIN.get(t, ()), f"{t}.{col} is in both")
        finally:
            db.close()

    def test_plain_settings_are_the_reviewed_ones(self):
        self.assertEqual({k for k, d in settings.SETTINGS.items() if not d.private}, PLAIN_SETTINGS)


# ---------------------------------------------------------------- what the app's log says about a failure

# what an exception's message might quote (not on a line of code, which a traceback shows)
RECORD_TEXT, FILE_PROBLEM = "FICTIONAL-RECORD-TEXT Hemoglobin 13.1", "Fictional-Oncology-Visit.xml is not well-formed XML"


class QuietLogs(unittest.TestCase):
    def capture(self, logger):
        """What the "sanguity" handler (or, for uvicorn's logger, a handler like it) writes."""
        out = io.StringIO()
        h = logging.StreamHandler(out)
        h.setFormatter(logging.Formatter("%(message)s"))
        if logger.startswith("sanguity"):
            h.addFilter(main.QuietTracebacks())   # as main's own handler has
        lg = logging.getLogger(logger)
        lg.addHandler(h)
        was, lg.propagate = lg.propagate, False   # only here, not on the test's own output too
        self.addCleanup(setattr, lg, "propagate", was)
        self.addCleanup(lg.removeHandler, h)
        return out

    def test_a_failure_is_logged_without_its_message(self):
        for name in ("sanguity.jobs", "sanguity.sync", "uvicorn.error"):
            out = self.capture(name)
            try:
                try:
                    {}[RECORD_TEXT]
                except KeyError as e:
                    raise ValueError(FILE_PROBLEM) from e
            except ValueError:
                logging.getLogger(name).exception("import job %s failed", 7)
            text = out.getvalue()
            self.assertIn("import job 7 failed", text, name)
            self.assertIn("builtins.ValueError", text, name)
            self.assertIn("builtins.KeyError", text, name)
            self.assertIn("test_security_refresh.py", text, name)   # where it happened
            self.assertNotIn("FICTIONAL-RECORD-TEXT", text, name)
            self.assertNotIn("Oncology", text, name)

    def test_no_module_logs_an_exceptions_words(self):   # #1065
        """The rule, by a scan of every module of the server (not a list of them): where an exception is caught, what
        goes to the log (print, or a logger's call) never holds its words (the exception itself, str(), repr() or its
        args), which can quote a file's name or a record: its type, its strerror, where it happened. (A logger's
        exception() is fine: main.QuietTracebacks drops the message.)"""
        LOGGERS = {"log", "logger", "logging", "_log"}

        def logs(call):
            f = call.func
            return isinstance(f, ast.Name) and f.id == "print" or (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name)
                                                                   and f.value.id in LOGGERS and f.attr != "exception")

        def words(node, name):   # the exception's words: not type(e), nor an attribute but its args
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "type":
                return False
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == name:
                return node.attr == "args"
            if isinstance(node, ast.Name):
                return node.id == name
            return any(words(c, name) for c in ast.iter_child_nodes(node))
        found, seen = [], 0
        for base, _, files in os.walk(os.path.join(ROOT, "server")):
            for fn in sorted(f for f in files if f.endswith(".py")):
                path = os.path.join(base, fn)
                with open(path, encoding="utf-8") as f:
                    tree = ast.parse(f.read())
                seen += 1
                for h in ast.walk(tree):
                    if isinstance(h, ast.ExceptHandler) and h.name:
                        found += [f"{os.path.relpath(path, ROOT)}:{n.lineno}" for n in ast.walk(h) if isinstance(n, ast.Call) and logs(n)
                                  and any(words(a, h.name) for a in [*n.args, *(k.value for k in n.keywords)])]
        self.assertGreater(seen, 50, "every module")
        self.assertEqual(found, [])
        # and the scan sees one that does
        bad = ast.parse("try:\n    pass\nexcept ValueError as e:\n    print(f'failed ({e})')\n    log.warning('x %s', str(e))\n")
        h = next(n for n in ast.walk(bad) if isinstance(n, ast.ExceptHandler))
        self.assertEqual(sum(1 for n in ast.walk(h) if isinstance(n, ast.Call) and logs(n) and any(words(a, h.name) for a in n.args)), 2)

    def test_main_installs_the_filter(self):
        self.assertTrue(any(isinstance(f, main.QuietTracebacks) for h in main.log.handlers for f in h.filters))
        self.assertTrue(any(isinstance(f, main.QuietTracebacks) for f in logging.getLogger("uvicorn.error").filters))

    def test_a_failed_import_logs_no_file_name(self):
        out = io.StringIO()
        h = main.log.handlers[0]
        old = h.setStream(out)
        self.addCleanup(h.setStream, old)
        db = dbm.connect()
        try:
            uid = accounts.create(db, "ivy", password="lantern harbour crow pebble")[0]
            pid = prof.create_profile(db, "Ivy Example (fictional)", owner_id=uid)
            up = uploads.create(db, pid, uid)
            name = "Fictional-PRIVATE-Clinic-Summary.xml"
            uploads.add_file(db, pid, up, name, [b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><ClinicalDocument/>'])
            uploads.finish(db, pid, up)
            jid = jobs.submit(db, pid, up, uid, "ccda")   # run by the app's own import worker
            for _ in range(200):
                j = db.execute("SELECT state, message FROM jobs WHERE id=?", (jid,)).fetchone()
                if j["state"] in ("failed", "preview", "done"):
                    break
                time.sleep(0.05)
            self.assertEqual(j["state"], "failed")
            self.assertIn("PRIVATE", crypto.dec(j["message"]))   # the person is told, encrypted at rest
        finally:
            db.close()
        # the worker records the state first and logs after (jobs.run), so the state alone doesn't mean the line is there
        for _ in range(200):
            text = out.getvalue()
            if f"import job {jid}" in text:
                break
            time.sleep(0.05)
        self.assertIn(f"import job {jid}", text)
        self.assertNotIn("PRIVATE", text)

    def test_a_setup_build_that_cant_be_loaded_logs_where_only(self):   # #1065
        """profiles.sync_build printed the setup build's import error, its message and all (which can quote a record):
        it's logged as the others are, where it failed, never the message; its admins are still told why (build_error)."""
        out = self.capture("sanguity.profiles")
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Setup build (fictional)", owner_id=accounts.create(db, "bea", password="harbour lantern crow pebble ivy")[0])
            db.execute("UPDATE profiles SET linked_build=1, build_mtime=NULL WHERE id=?", (pid,))

            def fails(*a, **k):
                try:
                    {}[RECORD_TEXT]
                except KeyError as e:
                    raise ValueError(FILE_PROBLEM) from e
            with mock.patch.object(prof, "build_version", return_value="1:1|-"), mock.patch.object(prof, "import_dataset", fails):
                why = prof.sync_build(db, pid)
        finally:
            db.close()
        text = out.getvalue()
        self.assertIn(f"couldn't load the built records into profile {pid}", text)
        self.assertIn("builtins.ValueError", text)
        self.assertIn("test_security_refresh.py", text)   # where it happened
        self.assertNotIn("FICTIONAL-RECORD-TEXT", text)
        self.assertNotIn("Oncology", text)
        self.assertIn("Oncology", why[pid], "its admins are told why")


# ---------------------------------------------------------------- (#1188) the old addresses go only to the app's pages

MOVED_JS = r"""
const vm = require("vm"), fs = require("fs"), src = fs.readFileSync(process.argv[1], "utf8"), out = {};
for (const a of JSON.parse(fs.readFileSync(0, "utf8"))) {
  const u = new URL(a), went = [];
  const ctx = {location: {pathname: u.pathname, hash: u.hash, search: u.search, href: u.href, replace: t => went.push(t)},
    document: {body: {dataset: {}}}, addEventListener() {}, URL};
  try { vm.runInNewContext(src, ctx, {filename: "moved.js"}); } catch (e) { went.push("THROWS " + e.message); }
  out[a] = went.map(t => t.startsWith("THROWS") ? t : (r => r.protocol + "//" + r.host + r.pathname + r.search + r.hash)(new URL(t, u.href)));
}
console.log(JSON.stringify(out));
"""


def moved(addresses):
    """{address: [where moved.js sent the browser, resolved against the page]}, run in node as the page runs it"""
    r = subprocess.run(["node", "-e", MOVED_JS, os.path.join(ROOT, "www", "js", "moved.js")], input=json.dumps(addresses),
                       capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # in CI, a missing node fails
class Moved(unittest.TestCase):
    """ASVS 5.1.5 (docs/security-review.md): no redirect takes an address from the request. account.html and admin.html
    sent the browser to whatever their # held when it had ".html" in it: a link naming the real install opened
    someone else's look-alike sign-in page (and a javascript: one reached location.replace)."""
    BASE = "https://health.example.test"

    def test_a_hostile_hash_stays_on_the_install(self):
        hostile = ["https://evil.example/login.html", "//evil.example/a.html", "https:evil.example/x.html",
                   "%68ttps://evil.example/login.html", "javascript:alert(document.domain)//.html",
                   "data:text/html,<script>alert(1)</script>.html", "x.html/../../api/logout", "constructor", "__proto__",
                   "toString", "%E0%A4%A", "\\\\evil.example/a.html"]
        pages = ["/account.html", "/admin.html", "/settings.html", "/sharing.html", "/import.html", "/connect.html",
                 "/providers.html", "/sub/account.html"]
        got = moved([f"{self.BASE}{p}?profile=2#{h}" for p in pages for h in hostile])
        known = {"/settings.html", "/sharing.html", "/sources.html", "/sub/settings.html", "/sub/sharing.html", "/sub/sources.html"}
        for a, went in got.items():
            for w in went:
                self.assertFalse(w.startswith("THROWS"), (a, w))
                u = urllib.parse.urlsplit(w)
                self.assertEqual(f"{u.scheme}://{u.netloc}", self.BASE, (a, w))
                self.assertIn(u.path, known, (a, w))
                self.assertRegex(u.fragment, r"^[\w-]*$", (a, w))
                self.assertNotIn("evil", w, (a, w))
        self.assertEqual(got[f"{self.BASE}/account.html?profile=2#https://evil.example/login.html"],
                         [f"{self.BASE}/settings.html?profile=2#security"], "its first group, as with no #")

    def test_the_old_addresses_still_go_where_they_went(self):
        want = {"/account.html": "/settings.html#security", "/account.html#passkeys": "/settings.html#passkeys",
                "/account.html?profile=2#profiles": "/sharing.html?profile=2#people", "/admin.html": "/settings.html#general",
                "/admin.html#activity": "/settings.html#installLog", "/admin.html#labs": "/sharing.html#labmatches",
                "/settings.html#watch": "/sources.html#phone", "/settings.html#this%20person": "/sharing.html#about",
                "/sharing.html#newProfile": "/guide.html?new", "/import.html#link": "/sources.html#link",
                "/import.html": "/sources.html#upload", "/connect.html#admin": "/settings.html#admin",
                "/providers.html": "/sources.html#portals"}
        got = moved([self.BASE + a for a in want])
        self.assertEqual({a[len(self.BASE):]: w for a, w in got.items()}, {a: [self.BASE + w] for a, w in want.items()})


# ---------------------------------------------------------------- nginx keeps no access log

class Nginx(unittest.TestCase):
    def test_no_access_log(self):
        with open(os.path.join(ROOT, "nginx.conf"), encoding="utf-8") as f:
            conf = f.read()
        lines = [l.split("#", 1)[0].strip() for l in conf.splitlines()]
        server = lines[next(i for i, l in enumerate(lines) if l.startswith("server {")):]
        first_location = next(i for i, l in enumerate(server) if l.startswith("location"))
        self.assertIn("access_log off;", server[:first_location])
        for l in lines:   # nowhere turned back on
            if "access_log" in l:
                self.assertRegex(l, r"\baccess_log off;")
        with open(os.path.join(ROOT, "docker", "nginx-main.conf"), encoding="utf-8") as f:
            self.assertIn("access_log off;", f.read())   # the released image's main configuration

    # (#1188) the locations whose request line carries a token, a sign-in code or a file's name
    QUIET = (r"location = /connect/return", r"location ~ ^/api/profiles/\d+/calendar\.ics$", r"location = /api/share/view",
             r"location ~ ^/api/profiles/\d+/uploads/\d+/files$")

    def test_no_error_log_of_a_request_line_with_a_token(self):
        """nginx's error log writes the request line (`request: "PROPFIND /api/profiles/1/calendar.ics?token=…"`) when
        limit_except refuses one, or the app can't be reached: those locations log nowhere, at any level."""
        with open(os.path.join(ROOT, "nginx.conf"), encoding="utf-8") as f:
            conf = f.read()
        blocks, cur, depth = {}, None, 0
        for l in (l.split("#", 1)[0].strip() for l in conf.splitlines()):
            if cur is None and l.startswith("location"):
                cur, depth = l.split("{", 1)[0].strip(), 0
                blocks[cur] = ""
            if cur is not None:
                blocks[cur] += l + "\n"
                depth += l.count("{") - l.count("}")
                if depth <= 0:
                    cur = None
        for loc in self.QUIET:
            self.assertIn(loc, blocks)
            self.assertRegex(blocks[loc], r"(^|\s)error_log /dev/null crit;", loc)
        for loc, body in blocks.items():   # a location that refuses by method carries one, or names nothing secret
            if "limit_except" in body and "ocr/languages" not in loc:
                self.assertIn("error_log /dev/null crit;", body, loc)


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        shutil.rmtree(TMP, True)
