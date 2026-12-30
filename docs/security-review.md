# Security review against OWASP ASVS

The review from issue #8, of Phase 1 (#79, #81), refreshed in #203 for everything added since: uploads and
imports, typed-in records and corrections, settings, connected sources and their sync controls, outside
connections, SMART Health Links, the provider directory, calendar feeds, the journal, medications, costs, the visit
summary PDF, share links, phone and watch uploads per profile (Health Connect and Health Auto Export), offline
records on a phone, the Sources and Sharing pages, Settings (its Install part for admins: the Admin page before #991), backups there and the first-run guide.

- **Standard:** OWASP ASVS 4.0.3, Level 2. The chapters: V2 authentication, V3 sessions, V4 access control, V5
  validation and encoding, V6 stored cryptography, V7 errors and logging, V8 data protection, V9 communications,
  V12 files, V13 API and V14 configuration. Level 3-only requirements are left out.
- **Code reviewed:** `main` after Phase 6's first wave (#199, #200, #165, #201, #58, #213 and #34), plus the fixes in
  the branch for #203. Every route in `server/main.py` and `server/routes_*.py`, and the modules behind them.
- **Reviewed:** 17 November 2026 (#203). The sections below describe the app as of that review, with the settings, limits and HTTPS lines since corrected. The features added after it (follow-ups, records requests, family history, key documents, Costs' plan years and bills, insurance cards, notifications, text recognition, the emergency card, the journal's spots) each have a section of their own under [Features since Phase 1](#features-since-phase-1), written from the code as of 0.3.7 (#1471), as are [Reachable without an account](#reachable-without-an-account) and [Settings that change who can reach what](#settings-that-change-who-can-reach-what) (#1343). Phase 1 was reviewed on 15 November 2026 (#79, #81).
- **In scope since #203:** the watch receiver's checking of each profile's secret (`watch/receiver.py`, #46, #148).
- **Out of scope:** `tools/anonymise.py` (#34) is a tool you run on your own computer, on your own export, before
  sharing a sample; the server never runs it and it opens no connection. Its limits are in
  [anonymising-exports.md](anonymising-exports.md). It parses XML with expat, with entity declarations refused, and
  refuses unsafe zips (`tests/test_anonymise.py`).

**Results**

| Result | Meaning |
|---|---|
| **Met** | The requirement holds. The reason says where in the code. |
| **Fixed** | Not met on `main` at Phase 1. Fixed in the branch that added this document (see [Fixes made](#fixes-made)). |
| **Fixed (#203)** | Not met on `main` before #203. Fixed in its branch, with the test named (see [Fixes made in #203](#fixes-made-in-203)). |
| **Issue #n** | Not met. The work, or the decision, is in that issue. |
| **Accepted** | Not met as written, on purpose for a self-hosted household app (see [Accepted deviations](#accepted-deviations)). |
| **N/A** | Sanguity has no such feature. |

## Summary

Phase 1 held up well, and the features since keep to its patterns. Every route that touches a profile checks the
caller's role on it, and a profile that isn't shared with you is reported as not found, admins included. Every
record, file and secret added since is encrypted at rest. The three ways in without a session (a share link, a
calendar feed, the phone's upload secret) are random 256-bit tokens of which only a hash or a sealed copy is kept,
each revocable and each scoped to one profile. Every request to another server goes through one gateway
(`server/net.py`) that refuses any host nobody connected and records each contact.

The refresh found three gaps in the code, all fixed with tests, and older statements in this document that later
features had made untrue:

| Severity | Finding | Result |
|---|---|---|
| Medium | nginx's access log, on by default in the `compose.yaml` install, recorded each request line: an uploaded file's name (`?path=`), a provider search (`?q=`), a document's own file name and a connected source's sign-in code (`/connect/return?code=`). | **Fixed (#203)**: `access_log off` |
| Medium | Wrong share-link and calendar-feed tokens were throttled per address, and a waiting address was refused before its token was even looked up. Behind a reverse proxy everyone shares its address, so ten wrong tokens from a stranger shut every share-link holder and calendar app out for up to 15 minutes, again and again. | **Fixed (#203)** |
| Low | A failed import, a failed pull or an error in a request wrote the exception's message to the app's log. An importer's message names your file ("Oncology visit.xml isn't well-formed"), and an unexpected `KeyError` can quote a record. | **Fixed (#203)** |
| Low | This document said the app makes no outbound requests, takes no uploads and caps every request at 64 KB. All three stopped being true in Phases 2-4. | **Fixed (#203)**: V5, V9 and V12 below |

Ten smaller points are accepted as they are, with why ([Accepted deviations](#accepted-deviations), #203), and
four are written up as [follow-ups](#follow-ups).

## Who can reach what

Roles are per profile: owner, editor, viewer. Admin is an account flag for managing accounts and the install; it
gives no access to anyone's records. A share link and a calendar feed carry their own token and no session.
`tests/test_security_refresh.py` lists every API route with what it needs and fails when a route is added or its
check changes without updating the list, and it exercises this table against a live app (`Reach.test_the_access_table`).

**Access while a write waits.** Access is checked again as each change is saved, so a change to who may use a profile counts
at once. What a request was let in by is asked again inside `dbm.transaction`, right after it takes the write lock, for
the connection that request has (`main._recheck_access`, kept on `db.Connection` by `main.need` and the admin check, never
in a table keyed by anything that outlives the connection): the sign-in is still there and its account enabled (else
401), the role on each profile still what the route asked, the strongest it asked of that profile (else 404 or 403,
`need`'s own words), an admin still an enabled admin with a live session (else 403, as the admin check says). So a person
removed, lowered to viewer, disabled or signed out, or an admin demoted or disabled, while their request waited for
another writer, is refused and nothing is written; the write is rolled back, and what the request made before the lock
(an upload's file, a photo) is removed. A route's file or setting written beside its rows (the settings kept for the
next start, a text recognition language removed) is written inside that transaction, after the check. A request let in by
the sign-in alone (a new profile, a new notification address) has its session confirmed in the transaction. The review of
an import is the same: saving it, reading it again, deciding a scanned value, cancelling it and the job a Health Link
makes are each saved inside one. A write that no request makes (the schedule, the start-up, `server.manage`, the saving of
an import already confirmed) asks nothing; neither does one made inside a transaction the route opened itself after its
own check (it was read under that lock). A route whose own write ends the caller's access (leaving a profile, removing a
profile or an account, demoting oneself) opens no second transaction after it, so nothing is asked of access it ended
itself. The check costs two or three indexed reads a write (about 0.1 ms). A bearer caller with no sign-in (the phone
receiver, a share link, a calendar feed, a reset code, signing in, first-run setup) has no session to ask. Every write
route has its request made in `tests/test_access_at_the_write.py`, found from the app's own route list, with the access
ended in the moment before its first lock (removed, lowered, disabled; an admin demoted, disabled): the refusal and
nothing written, the settings file for the next start and the language files among it; a route it can't reach a write of
is listed there with why, as is one that asks only for a viewer's role (what each person keeps for themself), and the ways an import waiting for review is changed are asked one by one. Left as they are: an
import already confirmed still saves (its confirming was asked), and a connected source's pull asks no one: Sync now only
makes the connection due, and the pull is a write no request makes.

| What | Viewer | Editor | Owner | Admin (not a member) | Share-link holder | Calendar feed |
|---|---|---|---|---|---|---|
| A profile's records: Overview, Timeline, Labs, Body and activity, Costs, Medications, documents and their list (`GET /api/profiles/{pid}/documents`, the Documents tab, #1399: from the records, the documents rows and their text's state; no file read, not logged; a document downloaded with `?download=1` is named by its record's day and title, made on the server, and logged as opened as any); a record's details by `GET /api/profiles/{pid}/details?ids=` when it's opened (#217); the visits the workout rules count, matched on the server, by `GET /api/profiles/{pid}/visit-workouts` (#1468) | Read | Read | Read | No (404) | Only the sections, labs and dates the link was made with; no documents, report text or settings | Upcoming appointments and expected lab draws, minimal by default |
| A watch's ECG recordings and irregular rhythm notifications (#182): the events with the records, a recording's samples by `GET /api/profiles/{pid}/watch/ecg/{name}` when its drawer opens | Read | Read | Read | No (404) | Only if its owner ticks "ECGs and irregular rhythm notifications" (#225, unticked by default): the date and what the device said, never the samples | No |
| The journal | Read | Add, change, delete | Add, change, delete | No | If the link includes it (without who wrote what) | No |
| The journal's photos (#161): `GET /api/profiles/{pid}/journal/photos/{id}`, sent first by `PUT …/journal/photos` | Read | Send, attach, remove | Send, attach, remove | No (404) | Only if its owner ticks "Photos in the journal" too (unticked by default; offered only when there are some), each fetched with the token like the view | No |
| The journal's spots (#1139): a photo tagged as its entry is saved; `PUT …/journal/spots/{sid}` (rename), `POST …/spots/{sid}/merge`, `DELETE …/spots/photos/{id}` (untag) | Read (in the records) | Tag, rename, merge, untag | Tag, rename, merge, untag | No | No (a link's photos never say their spot) | No |
| Insurance cards (#1137): `…/insurance`, a card's photo by `GET …/insurance/{id}/front` or `/back`; (#1168) `POST …/insurance/read` (a photo read by text recognition, kept nowhere) and `GET …/insurance/suggestions` (from the records), owners and editors only | Read | Add, change, remove; send and take off photos; read a card, suggestions | Add, change, remove; send and take off photos; read a card, suggestions | No (404) | Only if its owner ticks "Insurance cards" (unticked by default; offered only when there are some): every plan, whatever the dates, each photo fetched with the token like the view | No |
| The medication log (#235): `…/medications/doses` | Read | Log, correct, remove | Log, correct, remove | No | Only if its owner ticks "Medication log" (unticked by default), in the link's dates, notes included | No |
| Your own medications and your changes to the records' (#1091), stopped taking and started again (#1161): `…/medications/own`, `…/listed`, `…/hidden`, `…/stopped`, `…/again`, `…/taking` | Read | Add, change, remove, hide, show again, mark stopped or started again | Add, change, remove, hide, show again, mark stopped or started again | No | No | No |
| Costs' plan years and bills (#1127, #1128): `…/costs/plans`, `…/costs/bills` | Read | Add, change, remove | Add, change, remove | No | No | No |
| Costs' tax-year report (#1136): `GET …/costs/tax-report?year=` (a preview, or the zip) | Download | Download; set the tax year's first month | Download; set the tax year's first month | No | No | No |
| Follow-ups from a visit (#1138): `…/followups` | Read | Add, change, mark done, remove | Add, change, mark done, remove | No | No | Each one not done with a date, all day, "Sanguity follow-up" unless that one was set to show its words, in the feed of whoever set it alone (#1194) |
| Visit prep (#1668): `…/prep`, `…/prep/{id}/items` | Read the shared items and their own; make an appointment's prep; add, change, mark asked, reorder and remove items only they can see; list what may be pulled in since the last visit (`…/prep/{id}/candidates`); tick, answer and carry their own items; read the visits a past appointment may have been (`…/prep/{id}/match`) | As a viewer, and add, change, mark, reorder and remove shared items, anyone's (so removing someone else's shared items one by one, then the prep, is theirs too); move a prep to another appointment; remove a prep whose shared items are all theirs; tick, answer and carry shared items; match a prep to a visit the records offer, mark it done, make a follow-up from an item | As an editor, and remove a prep holding others' shared items at once | No (404) | No | No |
| Records requests (#1133): `…/requests`, `…/requests/{id}/import` | Read | Add, change, link to an import, remove | Add, change, link to an import, remove | No | No | Each one waiting or extended on its response date, all day, "Sanguity records request" unless that one was set to show who it went to, in the feed of whoever set it alone (#1194) |
| Appeals of claims (#1673): `…/appeals`, `…/appeals/{aid}`, `…/appeals/{aid}/show` (a dispute of a bill too, claim appeals 3) | Read; show its words in their own calendar feed | Add, change, remove; their own feed's choice | Add, change, remove; their own feed's choice, and end others' | No (404) | No | Each one drafting or sent, or decided with a next level not added yet, on its next date, all day, "Sanguity appeal" unless that one was set to show its words, in the feed of whoever set it alone, and only while it's Full (#1194) |
| What's new on Labs → Latest (#1259): `GET …/latest/seen` (which imports brought results new to you), `PUT …/latest/seen` (you left Latest: your marker moves on) | Their own marker | Their own marker | Their own marker | No (404) | No | No |
| What's new since the last import (#1670): `GET …/news` (what others' imports brought since your marker: counts, days, the results their report or a range from settings flags), `GET …/news/import/{iid}` (the same for one import of the profile), `PUT …/news/seen` (Done: your marker moves on) | Read; their own marker | Read; their own marker | Read; their own marker | No (404) | No | No |
| Medication reminders (#162): `…/medications/reminders` | Read | Set, change, turn off, remove | Set, change, turn off, remove | No | No | Each time as a recurring event, "Medication" unless the feed is set to full details; on unless the feed's person turns them off |
| A medication's supply numbers for refill running low (#1667): `GET …/medications/supply` (each current medication's count for today), `PUT …/medications/supply` (its usual supply, days before, Remind me, not counted), `POST …/medications/supply/counts` and `DELETE …/medications/supply/counts/{i}` (what's left on a day) | Read | Set; note and remove counts | Set; note and remove counts | No (404) | No | With Remind me on and a count that ends today or later: all day, from its days before the end, "Sanguity refill"; the medication's name and end day only in a feed its own person set to Full, while it lists medication reminders (refill 6) |
| The phone's and watch's measures in a visit summary or a share link (#225): home blood pressure, glucose, temperature, blood oxygen, respiratory rate, VO2 max, immunizations, BMI and growth | Read (summary) | Read (summary) | Read (summary; ticks them for a link) | No | Only the measures its owner ticked (each unticked by default), in the link's dates; cycle tracking never | No |
| About this person: birth date, sex used for reference ranges, height history (#194) | Read | Change; add and remove heights | Change; add and remove heights | No | Only if its owner ticks About this person (unticked by default) | No |
| Import history | Read | Undo, rename | Undo, rename | No | No | No |
| Upload files, import (preview, save, discard), type in records, corrections (with similar entries and category rules, #237), "same result", cost marks, Waiting for you (`GET …/look`, `…/look/count`, #1648) and its answers (`POST`/`DELETE …/look/marks`, #1671) unit choices (`POST …/look/units`, `DELETE …/look/units/{id}`, #1648) and a result's date fixed (`POST …/edits/result-day`, `POST …/look/dates`, #1671) | No (403) | Yes | Yes | No | No | No |
| Export everything (zip): the activity log in it only for an owner (#589); visit prep's shared items, and the exporter's own Only me items alone (visit-prep 8) | No | Yes (no activity log) | Yes | No | No | No |
| Connected sources: see a profile's | Yes | Yes | Yes | No | No | No |
| Connected sources: connect, sync now, choose what's pulled, fetch an attachment, disconnect | No | Yes | Yes | No | No | No |
| Phone and watch: the upload secret and setup | No | Yes (a new secret replaces the old; one goes when its maker can no longer change the profile, #929) | Yes | No | No | No |
| Cycle tracking (#183): see its records and setting | No (403; not told it exists) | Yes | Yes | No | Never | No |
| Cycle tracking: turn on or off, delete all of it | No | No | Yes | No | No | No |
| A SMART Health Link pasted on Sources | No | Yes (after confirming) | Yes | No | No | No |
| The visit summary PDF (with the visit's questions and notes as the person sees them) | Yes | Yes | Yes | No | No | No |
| A lab day's PDF (#1258): `POST …/summary/lab-day`, the day's results and the charts asked for, logged as the summary's PDF | Yes | Yes | Yes | No | No | No |
| The emergency card (#1126): its preview, PDF and lock-screen image (`/api/profiles/{pid}/emergency`), files the person keeps | Yes (the saved card) | Yes | Yes | No (404) | No | No |
| The emergency card's editor (#1162): what the records suggest, and saving what's on it (`PUT /api/profiles/{pid}/emergency`, encrypted) | No | Yes | Yes | No (404) | No | No |
| Blood type and emergency contacts under About this person (#1126) | Read | Read and change | Read and change | No (404) | No (not in "About this person") | No |
| Key documents (#1135): a document marked as an advance directive, a power of attorney, a POLST..., with where it's kept (`/api/profiles/{pid}/keydocs`), kept in the documents' catalogue since DOC-2 | Read | Read and mark | Read and mark | No (404) | No | No |
| Settings: read; their own settings | Yes | Yes | Yes | Their own only | No | No |
| Settings: the profile's (tabs, ranges, milestones, ...), and starting them from a condition's preset (#186, `GET /api/profiles/{pid}/condition-presets`) | No | Yes | Yes | No | No | No |
| A calendar feed of the profile for themself (marked for the internet only while a sharing port is on, #1339) | Yes | Yes | Yes | No | No | No |
| Everyone's calendar feeds of the profile: see, revoke | No | No | Yes | No | No | No |
| Share links: make, list, revoke (marked for the internet only while a sharing port is on, #1339) | No | No | Yes | No | No | No |
| Who has access: see | Yes | Yes | Yes, and whose account an admin has disabled (#314) | No | No | No |
| Who has access: share, change roles, remove someone | Leave only | Leave only | Yes | Repairs a profile with no active owner only | No | No |
| The profile's activity log | No | No | Yes | No | No | No |
| Rename or delete the profile | No | No | Yes | No | No | No |
| The demo profile on Settings → Install → General (#1101, an admin's page): its name, Open it; Remove demo, which deletes it whole (after a fresh check, #1208) | Its name, if an admin | Its name, if an admin | Its name and Remove demo, if an admin | Told there's one, nothing of it; Remove answers 404 (#1474) | No | No |
| Outside connections (Settings → Install) | Empty list | Their profiles' entries | Their profiles' entries | The whole install | No | No |
| Notifications (#1130): turn on new records, dose reminders and supply running low (and Say which medication beside it, #1667) for the profile, for themself, sent to their own unguessable topic (`/api/me/notify`; a new topic, a test, the mark of one made new along with another change taken off, #1558); the notification server, its write-only access token and Test (`/api/settings/install/notify`) | Yes, for themself | Yes, for themself | Yes, for themself | The server, the token (after a fresh check) and Test | No | No |
| Accounts, require two-factor, sign-in notices, account activity | No | No | No | Yes (with their own second factor) | No | No |
| Connected-source apps (vendor setup), lab-name matches, install settings, backups | No | No | No | Yes (with their own second factor; the most powerful changes, and every change to an install setting (#1006), also need a fresh check) | No | No |
| Off-site copies (#156): `/api/offsite…` | No | No | No | Set up, change, test, send, check, bring back, delete, turn off (with their own second factor; setting up or changing where copies go, a recovery phrase, keeping fewer, bringing a copy back, deleting copies and turning off also need a fresh check); never on the sharing port, hidden in the demo | No | No |
| The update notice (#1597): a newer release's upgrade notes (GitHub's text, shown as text only, never markup or links), Back up now, how to update; "Updated to" once after an update, and dismissing it (`POST /api/settings/install/updates/seen`); `/api/me` says to every account that an update holds changes (`updating`, its version), and to admins how the last one ended (`update_ended`) until dismissed through `…/updates/seen` | No | No | No | Yes (with their own second factor) | No | No |
| One-click update (#1598): what it can do now, Update now, Cancel and the run's progress (`/api/settings/install/updates/oneclick`, `apply`, `cancel`, `run`); never on the sharing port, hidden in the demo (`tests/test_updater.py` `Routes`) | No | No | No | Yes (with their own second factor; Update now and Cancel also need a fresh check) | No | No |
| The provider directory: search it | Yes | Yes | Yes | Yes | No | No |
| The provider directory: add or update Epic's and Oracle Health's lists, the weekly update (#992, `/api/provider-directory`) | No | No | No | Yes (with their own second factor; turning the weekly update on or off also needs a fresh check) | No | No |
| Text recognition (#1129): a document's recognised text, the search of documents' text | Yes | Yes | Yes | No | No | No |
| Reading a document's lab results (#1672, `POST …/documents/{doc}/read-results`): a copy of the document made an upload and read in the background as any import, to its review; the open logged as any | No | Start | Start | No (404) | No | No |
| Adding and deleting documents (#1400, `POST …/documents/add`, `DELETE …/documents/{doc}`): the files of an upload of the profile added as documents, each an import of its own; a document added on its own deleted with every copy of it, the copy that reading its lab results made too (the copy goes when those results are saved; Delete refuses in words while such a read waits, and takes a copy left by an earlier read); each write on the Documents page (Details, bulk, tags, links, rules and their Apply and Undo, Add, Delete, Read results) is asked again under the write lock like every write (below), so access lowered or ended while it was read or checked is answered 403 or 404 and nothing is written (#1398) | No (403) | Add and delete | Add and delete | No (404) | No | No |
| The documents' catalogue (#1401: `PUT …/documents/{doc}/details`, `POST …/documents/bulk`, `…/doc-tags`, `GET …/doc-zip`; #1766: `…/documents/{doc}/links`) | Read, download | Read, change | Read, change | No (404) | No | No |
| Document rules (#1402: `…/doc-rules`, `…/doc-rules/{rid}`, `…/apply`, `…/undo`) | Read | Read, change, apply, undo | Read, change, apply, undo | No (404) | No | No |
| Saved views of Documents (#1402, documents 5: `PUT …/doc-views`; each account's list in `GET …/settings`) | Their own | Their own | Their own | No (404) | No | No |
| Deciding a scanned read's values (#1672, `POST …/jobs/{jid}/scan`): confirm, change, leave, add or undo, at most 10,000 refs a request (64 KB a request at nginx; each ref at most 40 characters), applied to the review while it waits and nothing saved; the profile's own job only, else 404 | No | Yes | Yes | No (404) | No | No |
| A scanned read's page pictures (#1672, `GET …/jobs/{jid}/scan/page/{n}`): the sealed picture of a page of the document, shown beside its review while it waits; never kept by a browser (`no-store`), nothing logged | No | Yes | Yes | No (404) | No | No |
| Text recognition (#1129): its languages, import or download one (`/api/settings/install/ocr`) | No | No | No | Yes (with their own second factor and a fresh check; a language file's name, size and shape are checked, then Tesseract tries it with a time limit) | No | No |
| "What is this test?" pages (#163, `GET /api/lab-test-pages`): the app's own table of links, nothing of anyone's | Yes | Yes | Yes | Yes | No | No |
| Explanations (#1520, `GET /api/explanations`): what a lab, panel, unit or word on the page means, the app's own text, no profile data, `no-store`, no outside contact; never what a result means (401 without a session or with a share link or feed) | Yes | Yes | Yes | Yes | No | No |
| The lab spreadsheet template (#1383, `GET /api/import/templates/lab-results.csv`): the app's own file, offered when a spreadsheet is refused; nothing of anyone's | Yes | Yes | Yes | Yes | No | No |
| The diagnostic report (#1118): `GET /api/diagnostic`, typed fields only; the install's part to admins alone; the profiles part only for the profiles one is on, an admin's too | Their own | Their own | Their own | The install's part, and recent errors when they ask; no profile they aren't on | No | No |
| Household (#1669, `GET /api/household`): for each profile one is a member of, today's scheduled doses and what was logged, the medications running low by the supply count, the next three appointments, follow-ups dated within 14 days, the role; nothing of any other profile, an admin's included; each profile shown logged as opening its records (once a session) | Their own profiles' | Their own profiles' | Their own profiles' | Only profiles they're on | No | No |

Through the sharing port (#1339, off by default) only the last two columns' routes answer, for links and feeds
marked for the internet alone (`share_links.internet`, `calendar_feeds.internet`; any other is a wrong token there),
and the share page's own files (`route_policy.SHARING`, `route_policy.pages("sharing")`:
`server/route_policy.py:352`, `:360`, matched by `server/sharing.py:150` `Only.kind`): every other cell is the bare
404 there (`server/sharing.py:117` `refusal`), a session's cookie is neither read nor set (`server/sharing.py:134`,
`:138`; `server/main.py:806` `_session`), and an admin is no one (row 10 below).

Someone signed in to an account a profile isn't shared with gets 404 on every route of that profile. A share link
or a feed address opens nothing but itself: with it and no session, every other route answers 401, and a feed's
token is not a share link's token or the other way around (`Reach.test_a_share_link_or_feed_opens_only_itself`).
Another person's "Only me" visit prep item doesn't exist for anyone else, an owner included (404), nor do the
activity log's entries about it, in the log or an owner's export.

## Reachable without an account

What someone without an account can send the server, ranked by what the entry point parses (#1343): the more it
reads, the more review it gets. Before any route, every request passes `main.guard`: a name that isn't one of this
server's is refused once public addresses are set (`main._foreign_host`), and a state-changing `/api/` call needs the
`X-Sanguity` header and, when the browser sends an `Origin`, a same-site one. And on every route whose handler takes a
body model, FastAPI reads the request's body and decodes its JSON before the session dependency answers 401 (the
model's own checks come after it): so anyone can make the server decode up to 64 KB of JSON (nginx's cap for `/api/`,
and built-in HTTPS's; at an address that takes a photo by another method `main._body_refused` keeps JSON to the same) at any such route, signed in or not; nothing is written. The sizes are nginx's, and built-in HTTPS's own (`https_guard.Limits`,
the same table). Built-in HTTPS (`server/__main__.py:207` `https_server`, its protocol `HeadInTime` at `:216`):
- closes a connection whose request head hasn't arrived within 60 seconds (#1519) (`:25`, `:120`);
- closes one whose request body stops arriving for 60 seconds (#1640) (`:26`, `:125`);
- closes one whose whole request body hasn't arrived in its time, however its parts arrive: 60 seconds and a second
  for each 16 KB (16,384 bytes, the phone receiver's own floor) its Content-Length says, at most its route's cap, or
  the cap's time without a length (`:32-33`, `:98` `body_seconds`, `:134`). That is about a minute for 64 KB or less,
  every route's but the photos', a text recognition language's and an upload's, about 28 minutes for a 25 MB photo,
  and about 73 hours for a 4 GB upload;
- once a request is answered, waits for the rest of its body 30 seconds at most, then closes it (`:34`, `:107`);
- gives sending an answer a time of its own: closes a connection whose answer waits 60 seconds with its client taking
  none of it, as nginx's `send_timeout`, timed again each time the client takes some (`:35`, `:139-176`): while
  writing waits for the client, and while the connection closes with some of its answer unsent, once answered or
  once its keep-alive is over, however little is left (`:109`, `:147`, `:149-157`), on built-in HTTPS and on any plain
  listener using `HeadInTime`;
- sends its own 400 and 413 with `Connection: close`, so the connection closes once it's sent
  (`server/https_guard.py:59`);
- reads a request body of 64 KB or less whole, within its route's cap, before any route runs, as nginx does: one that
  doesn't all arrive gets a plain 400 and reaches no route, so it's no error in the log nor in the diagnostic report's
  recent errors (`server/https_guard.py:45`, `:66` `whole_body`, `:117-121`). A larger body (a photo's, a text
  recognition language's, an upload's) reaches its route as it arrives; its client going before it all came is no
  error either (`:132`);
- closes a connection past its 1,024 as it's made, without an answer (#1640) (`server/__main__.py:36`, `:65`).

Tests: `tests/test_server_settings.py` `test_b8_built_in_https_closes_an_unfinished_request_head_and_caps_connections`,
`test_b9_built_in_https_closes_a_body_that_stops_arriving_and_aborts_a_connection_past_the_cap`,
`test_b9b_built_in_https_gives_a_whole_body_its_time_and_closes_once_its_past`,
`test_b9c_a_body_cut_short_reaches_no_route_and_is_no_error`,
`test_b9d_built_in_https_gives_sending_an_answer_a_time_of_its_own`,
`test_b9e_a_closing_connection_whose_answer_isnt_taken_is_closed_in_its_send_time`.

In public demo mode (#1176) the visitor needs no account: every request is the built-in viewer, so what this table ranks is reached only as `route_policy.DEMO` lets it (below), and the sign-in and setup routes are HIDDEN there.

| Rank | Entry point | Untrusted input it parses | What it can write | Size and rate limits | Test |
|---|---|---|---|---|---|
| 1 | A SMART Health Link's server (whoever runs the host a pasted link names), once an editor has pasted the link and confirmed each host (`routes_shl.import_link`) | The manifest (JSON), compact JWEs (AES-256-GCM, DEFLATE inflated under the cap), FHIR JSON and SMART Health Cards (JWS, ES256, their issuer's JWKS) (`shl.fetch`, `shl.read_cards`); the import then reads the files in a child process (`server/sandbox.py`) | An upload, sealed, and its import job; nothing is saved until the editor saves the preview. Each host is recorded before it's contacted (`outside.record`) | HTTPS only (TLS 1.2 or later), public addresses only, the checked address connected to, redirects only on the same host, at most 3; `SHL_MAX_MB` (64) and `SHL_MAX_FILES` (50) for the whole link; each request within 4 x `SHL_TIMEOUT` (80 s), the link within 8 x (`shl._request`, `shl.LINK_WAITS`, #1550) | `tests/test_shl.py` `test_size_and_file_caps`, `test_unpacking_is_capped`, `test_private_and_http_targets_refused`, `test_redirect_to_another_host_not_followed`, `test_a_server_that_dribbles_is_cut_off_at_the_deadline`, `test_a_file_on_another_host_is_asked_about_first` |
| 2 | The phone receiver's `POST /ingest`, on `RECEIVER_PORT` (plain HTTP by default, A1) | Without a right secret: its headers, and a signed body read only to check its HMAC, never parsed. With a profile's secret (the phone, or whoever has it): the JSON of Life Dashboard or Health Auto Export (`watch/receiver.py` `H.do_POST`, `H._keep`) | Without a secret: nothing but in-memory counts and a log line by address. With one: that profile's slot alone: the upload archived sealed under `raw/`, folded into its sealed database and summary (a Life Dashboard upload whatever its `source` but `screen_time`, which is left out as before, since #1701, R4: no more than the secret already allowed, since one naming `health_connect` was always folded in); an upload it already has (the newest 10,000 a slot) is answered `ok` and not kept again (#1481) | `MAX_BODY` 32 MB; at most 256 connections open at once (`MOST_CONNECTIONS`: another is closed as it comes, said in the log once a minute with a count), a request's head all there within 60 seconds (`HEAD_SECONDS`), the body timed as below, so a 32 MB upload may still take up to about 35 minutes; an upload's JSON is refused (413) when its estimated parse (`common.json_cost`'s rule, `PARSE_MEMORY`, 768 MB) is more than that, before it is parsed, and with less than 256 MB or four times its size free on the data disk it is answered 503 with `Retry-After`, nothing kept; no header: 401 before the body; at most 4 unchecked bodies read at once (503), each averaging 16 KB a second after 30 s (408); 10 bad signatures an address in 15 minutes, then waits doubling to 15 minutes; wrong bearer secrets counted apart; at most 4 uploads with a right secret read and parsed at once, 2 of one profile's (#1482); (#1701) any body with a right secret, signed or bearer, nested past 64 levels: 400, nothing archived, its nesting counted before anything parses it (`server/nesting.py` `depth`: a pattern and a sum, no recursion; checked in `watch/receiver.py`, `strict_json` for a signed body and `bearer_json` for a bearer one, through `refusal`); its threads have the app's 4 MiB of stack (`server/__init__.py`); the strict parse is a signed upload's alone, and one's with `X-Signature` beside a right bearer secret (`watch/receiver.py:2445`: a sender that signs has said it speaks the protocol): a signed body that isn't JSON as the Life Dashboard Protocol reads it (not UTF-8, NaN or Infinity, a number no double holds, half a surrogate pair, a name twice) or isn't an object: 400, nothing archived (`:448` `strict_json`, `:472`); a signed upload of another major version (`"protocol"` other than none, null or `"1.x"`): 400, nothing archived (`:487` `protocol_1`); a bearer (Health Auto Export) body that isn't a JSON object: 400, nothing archived (`:478` `bearer_json`, `:484`); a right bearer secret picks the profile and the signature isn't checked (`:2390-2393`), but with `X-Signature` sent its body is read strictly all the same (`:2445`); each of these 400s is logged with why and from where, none of the upload's words (`:2467`); a bearer body is otherwise read as before, by `cycle.keep` at `:2470` (one that isn't JSON: 400, as before) | `tests/test_receiver_hae.py` `test_unsigned_refused_before_reading_its_body`, `test_bad_signatures_slow_the_address`, `test_a_flood_of_unchecked_bodies_is_answered_503`, `test_uploads_past_the_reads_at_once_are_answered_503`, `test_one_profiles_slow_uploads_dont_refuse_another_profiles`, `test_the_same_upload_sent_again_is_archived_once`, `test_a_signed_body_that_isnt_json_as_the_protocol_reads_it_is_refused_and_not_kept`, `test_a_signed_upload_of_another_major_version_is_refused_and_not_kept`, `test_a_health_auto_export_body_nested_past_64_levels_or_not_an_object_is_refused_and_not_kept`, `test_a_body_nested_ten_thousand_levels_is_answered_where_a_thread_has_1_mib_of_stack`, `test_each_upload_refused_400_is_logged_without_its_words`, `test_a_bearer_upload_that_also_signs_is_read_strictly`; `tests/test_receiver_poison.py` `test_an_upload_that_fails_part_way_leaves_nothing` |
| 3 | The OIDC callback, `POST /api/login/oidc/return` (and `/start`, which takes no body), while a provider is set up | From the browser: `state` (at most 200 characters), `code` (at most 2,000), `error` (shown only when it's valid UTF-8, at most 60), and the browser cookie. From the provider: the token answer and its ID token (a JWT: RS256 with a key of 2,048 bits or more, or ES256; every claim checked), and the JWKS (`oidc.finish`, `oidc.verify`) | A session and the device row, as a password's sign-in; the identity's last use and the name its provider gives (`oidc.used`); a failed sign-in's row (`alerts.record`) once the code reached the provider | 64 KB; a state used up as it comes back, 10 minutes, bound to the browser that started it; at most 10,000 waiting, the adding address group's oldest dropped first; the provider's answers at most 1 MB each (`oidc.MAX_BODY`) within `OIDC_TIMEOUT`; failures past the code throttled as a passkey's (`security.oidc_keys`); a failed discovery answered from memory for 30 s (#1551) | `tests/test_oidc.py` `test_every_bad_token_is_refused`, `test_a_state_is_good_once_in_the_browser_it_was_started_in`, `test_a_full_store_drops_the_flooding_addresss_own_never_anothers`, `test_made_up_returns_dont_count_and_a_known_browser_counts_on_its_own`, `test_lone_surrogate_in_return_error_or_code_is_refused`, `test_a_failed_discovery_is_remembered_for_a_while` |
| 4 | Passkey sign-in, `POST /api/login/passkey/options` and `/api/login/passkey` | A WebAuthn assertion (`credential`: its authenticator data, client data JSON and signature, checked by py_webauthn), its `state` (at most 200 characters) and, after a first step, its ticket (`passkeys.authenticate`) | A challenge kept in memory; on success a session and the device row; a failed sign-in's row | 64 KB; options throttled per account, known browser or address group (an IPv6 address's /64), and challenges capped per account or address group, 10,000 in all, 5 minutes each (#1569); answers throttled as sign-ins; a state that matches nothing isn't counted (#1187). Refused before anything is checked while Sign in with OIDC only is on and no first step was made (`main._oidc_only`) | `tests/test_api.py` `test_malformed_passkey_answer_and_options_flood_throttled`, `test_made_up_passkey_answers_dont_count_and_a_known_browser_counts_on_its_own`, `test_passkeys` |
| 5 | Password and code sign-in, `POST /api/login` and `/api/login/code`; and Log out, `POST /api/logout`, which reads only the session cookie and deletes that session | A username (cut at 64 characters) and a password (cut at 256), checked with Argon2id; a ticket and a 6-digit code or a recovery code (`main.login`, `main.login_code`) | On success a session, the device row and a rehashed password; a code's step, or a recovery code used; on failure a failed sign-in's row, kept 30 days | 64 KB; free tries 5 per account and address, 20 per address, 30 per account, then waits doubling to 15 minutes, and at most 100 wrong passwords an account in any hour (`security.Throttle`); a ticket lasts 5 minutes and 5 wrong codes; an account's codes stop after 100 wrong ones; at most `HASH_PARALLEL` hashes at once (503 past 2 s) | `tests/test_api.py` `test_throttle`, `test_wrong_passwords_sent_together_are_throttled_after_the_free_tries`, `test_one_account_guessed_at_from_ever_changing_addresses_gets_no_more_than_100_wrong_passwords_an_hour`, `test_wrong_codes_since_the_last_right_one_stop_code_sign_in`, `test_lone_surrogate_auth_is_refused_and_counted` |
| 6 | First-run setup, `GET` and `POST /api/setup`, while no account exists | The setup code (12 characters from the log or `setup-code.txt`, about 60 bits), a username, a password, a profile's name and the demo's box (`main.setup`) | The first account, an admin; the records already there made its own; a profile, and the demo profile if asked; a session. Once an account exists: 409, and the code is gone | 64 KB; throttled per address on its own key (`security.key("pair", "setup", …)`: the throttle's 5 free tries, then waits doubling, as `test_throttle` holds for sign-in), which no typed name can spell (`test_no_typed_username_spells_another_steps_throttle_key`); GET says only whether setup is due, whether records are waiting for the first account, the password's length, the sign-in lengths and where the code is | `tests/test_api.py` `test_a_flow`; `tests/test_first_run.py` `test_2_setup_with_the_demo` |
| 7 | Share links, `POST /api/share/view` | A JSON body: the token (20 to 100 URL-safe characters), and a photo's, a card's or a section's id (`routes_share_links._ask`, `share_links.find`) | The link's view count and last view, and one activity entry for each view and Show all, never for its photos (`share_links.viewed`) | 1 KB at nginx and as the app reads it; any refusal the same bare 404; 10 wrong tokens an address, 60 views and 60 photos a link in 15 minutes, then waits doubling; a working token is never held up by others' wrong ones (#203); on the sharing port (row 10) a link not marked for the internet is a wrong token, answered, counted and logged as one, its view neither counted nor logged (`routes_share_links.view`), and a view there is logged with "via": "internet" | `tests/test_share_links.py` `test_wrong_malformed_and_missing_tokens`, `test_throttled`, `test_no_cookie_is_set_and_none_is_read`, `test_checks_what_it_is_asked_for`, `test_revoked_expired_and_maker_no_longer_owner`; `tests/test_security_refresh.py` `Reach.test_a_share_link_or_feed_opens_only_itself`; `tests/test_sharing_port.py` `test_a_link_not_marked_is_a_wrong_token_there`, `test_counted_as_a_wrong_token`, `test_nothing_counted_or_logged_for_it`, `test_a_view_through_the_sharing_port_says_so` |
| 8 | Calendar feeds, `GET` or `HEAD /api/profiles/{pid}/calendar.ics?token=` | The profile's id and the token (20 to 100 characters) (`calendar.find`) | The feed's last fetch; a feed whose person can't view the profile any more is deleted | 1 KB at nginx; GET and HEAD only; 10 wrong tokens an address and 30 fetches a feed in 15 minutes, then waits doubling; on the sharing port a feed not marked for the internet is a wrong token, its fetch not kept (`routes_calendar.feed`), and its events link back only to the public address, else not at all | `tests/test_calendar.py` `test_wrong_token_tells_nothing`, `test_wrong_tokens_are_throttled`, `test_feed_stops_when_access_ends`; `tests/test_sharing_port.py` `test_a_feed_not_marked_is_a_wrong_token_there`, `test_without_a_public_address_none`, `test_at_the_public_address_where_one_is_set` |
| 9 | Static files and healthz: the pages, `css/`, `js/`, `fonts/`, `icons/`, the manifest, the service worker and `/connect/return`; `GET /api/healthz`; the receiver's `GET /healthz` | The path and the method only | Nothing | GET and HEAD with no body (nginx's allow-list; `https_guard.RULES` where the app serves them, `main.Headed`); any other path 404, any other method refused | `tests/test_pwa.py` `test_nginx_serves_them_with_the_same_types_and_headers`, `test_dev_server_sends_the_types_and_page_headers`; `tests/test_server_settings.py` `test_b3b_the_https_listener_serves_every_page_nginx_names`; `tests/test_outside.py` `test_static_files_have_the_pages_headers` |
| 10 | The sharing port (#1339), `SHARING_PORT`, off by default: reached from the internet, through a tunnel or reverse proxy or directly (`server/sharing.py:184` `sharing_app`, `server/__main__.py:233` `sharing_server`) | The method, the path and the Host; `X-Forwarded-For` only from a proxy named in `SHARING_TRUSTED_PROXIES`, read from the right (`server/sharing.py:51` `client_of`); past those, only rows 7 and 8 (`route_policy.SHARING`, `server/route_policy.py:352`), for links and feeds marked for the internet, the share page and the files it loads (`route_policy.pages("sharing")`, `:360`) and `robots.txt` (`server/sharing.py:150` `Only.kind`) | Nothing of its own; rows 7 and 8's | 120 requests a minute an address, every path counted, in memory (`sharing.Window`, `server/sharing.py:83`, counted at `:141`), then 429; nginx's caps on what it serves (`https_guard.Limits`, `server/sharing.py:148`), and a body read whole before the route runs, as nginx reads one (`https_guard.whole_body`, `server/https_guard.py:66`, read in `Limits` at `:117-122`); a request head within 60 seconds, each part of a body within 60 seconds of the one before, and 1,024 connections (`HeadInTime`, `server/__main__.py:39`, `:25-26`, `:36`, given at `:240-241`); no WebSocket (`ws="none"`, `server/__main__.py:240`; a WebSocket scope closed at `server/sharing.py:131`); any other path or method the bare 404, logged nowhere but its method at Debug (`server/sharing.py:145-147`); a name that isn't the sharing address's 400, unlogged (`server/sharing.py:143`); a cross-site refusal 403, unlogged too (`server/main.py:642`) | `tests/test_sharing_port.py` `test_only_the_listed_routes_and_files`, `test_each_address_gets_120_requests_a_minute`, `test_wrong_tokens_count_by_the_address_its_trusted_proxies_name`, `test_a_websocket_is_closed_unanswered`, `test_a_cross_site_refusal_is_logged_nowhere`, `test_nginxs_caps_on_what_it_serves`, `test_a_body_cut_short_reaches_nothing_and_is_logged_nowhere`, `test_a_link_not_marked_is_a_wrong_token_there`; `tests/test_server_settings.py` `test_g_python_m_server_opens_it_once_start_up_is_done` |

Other servers' answers are parsed too, but only once an admin has set them up or turned them on: the update check's
release notes (shown as text, `updates.py`), the notification server's answers, Epic's and Oracle Health's directory
lists (read in a child process), a language file's download, and a connected source's records (off by default,
#1096). `GET /api/login/oidc` takes nothing and says only the provider's button name, whether it's the only way in,
and, while it's switched off, why (never its host, #1592).

## Settings that change who can reach what

The settings that touch access, outside connections or encryption, and for each pair where one guard reads another
(taken from the guard's own condition in the code, not every combination), what happens and the test that holds it
(#1343). In public demo mode (#1176, `SANGUITY_DEMO=1`) every route has a verdict of its own: see "Public demo mode (#1176)" below. Outside it the demo profile (#1101) is a profile like any other.

| Settings | The guard's condition | What happens | Test |
|---|---|---|---|
| Sign in with OIDC only, and a provider set up | `oidc.only` is the switch and (`oidc.configured`: an issuer and a client ID, or `oidc.unusable()`: a provider the environment names that can't be used, #1714); `main._oidc_only` refuses a password and a passkey on its own while it holds | The switch can't be turned on before the provider is saved and the admin's own identity has signed in with it, nor the provider changed while it's on (`routes_oidc.install_put`); a provider the environment names but can't be used keeps it on, passwords still refused; `python -m server.manage oidc-only off` is the way back | `tests/test_oidc.py` `test_oidc_only_needs_the_admins_own_sign_in_and_server_manage_turns_it_off`, `test_a_value_that_fails_its_check_or_an_empty_file_never_lets_passwords_back_in` |
| Sign in with OIDC only, and Outside connections' sign-in provider switch, "No outside connections at all" or a blocked issuer | `outside.refusal` refuses the provider's hosts; `oidc.only` doesn't read those switches | Nobody signs in: passwords and passkeys on their own are refused, and the provider can't be reached. Turning either switch so is asked first, saying nobody signs in, passkeys included, and naming the commands that put it back (`outside._locks_out`, #1711); the sign-in page says the command too. Blocking a host of the provider's is asked first the same way (#1719; A15 remains) | `tests/test_oidc.py` `test_turning_the_provider_off_under_oidc_only_says_what_happens`, `test_blocking_the_providers_host_under_oidc_only_is_asked_first`; `tests/test_outside.py` `test_the_sign_in_page_without_the_provider_while_its_off` |
| Sign in with OIDC only, and the password as a fresh check, a password change and an admin's reset | `main.reauth` and `main._password` take no password while `oidc.only`; `main.must_change` holds nobody at a password change; `main._edit_check` refuses a one-time password | A code, a passkey or the provider's own fresh check (`prompt=login`, `max_age=0`) stands in for the password | `tests/test_oidc.py` `test_oidc_only_the_provider_stands_in_for_the_password_and_the_password_confirms_nothing`, `test_with_oidc_only_nobody_is_held_at_a_password_change_and_no_password_is_reset`, `test_oidc_only_needs_a_way_to_confirm_its_you` |
| Session lengths (`SESSION_DAYS`, `SESSION_HOURS_WITHOUT_2FA`, `SESSION_IDLE_MINUTES`), and a second factor or the provider's | `main._lifetime` uses the hours without a second factor when they're shorter and `accounts.signed_in_with_two` is false (no code or passkey of the account's own, and the session's sign-in not the provider's two factors); `main._over` judges from the sign-in too | A session from before the second factor went ends at the shorter length; idle sign-out is off at 0, and a page's own polling doesn't keep a sign-in in use (#1063); a shorter length is asked first, saying how many sign-ins it ends | `tests/test_api.py` `test_session_lifetime_follows_second_factor`, `test_a_page_polling_doesnt_keep_an_idle_sign_in`; `tests/test_settings.py` `test_a_shorter_sign_in_counts_the_ones_it_ends_and_asks` |
| The Secure cookie (`COOKIE_SECURE`), and how the request came: built-in HTTPS, or a trusted proxy's `X-Forwarded-Proto` | `main._secure`: Always and Never win; Automatic reads `request.url.scheme`; `config.session_cookie` names the cookie for it, and each request reads only its own (#1560) | Over HTTPS the cookie is `__Host-` and Secure; Never over HTTPS sends it as a plain cookie, and Always over plain HTTP means no browser keeps it (localhost aside): either change is asked first | `tests/test_api.py` `test_session_cookie_follows_scheme`, `test_cookie_flags`; `tests/test_settings.py` `test_a_value_set_past_what_the_page_takes_is_never_taken_weaker` |
| Built-in HTTPS, and the trusted proxies (`FORWARDED_ALLOW_IPS`) | `server/__main__.py` `https_server` runs uvicorn with `proxy_headers=False`, and `https_guard.ToBase` drops `X-Forwarded-Host`, `-Proto` and `-For` (#1518); `server_settings.asgi_app` applies the trusted proxies to the plain port alone | On the HTTPS port the address is the peer's and the scheme https, whatever the trusted proxies say | `tests/test_server_settings.py` `test_b2_the_https_listener_believes_no_forwarded_header_and_keeps_nginxs_limits`, `test_b5_the_https_listener_drops_forwarded_headers` |
| Built-in HTTPS, and the URL base | `https_guard.rule` takes the base off before matching nginx's caps; `https_guard.ToBase` sends `/` and the base to `<base>/` unless a proxy in front took it off; `config.cookie_suffix` names every cookie for the base | The caps and methods are the same under a base as without; `__Host-` cookies stay at `/`; a changed base signs everyone out | `tests/test_server_settings.py` `test_b_the_url_base_everywhere`, `test_b3_nginx_and_the_https_listener_cap_every_route_alike` |
| Built-in HTTPS, and HSTS | `https_guard.https_app` adds `Hsts` only when `HTTPS_HSTS` is on, and only to the HTTPS listener | Off by default; never sent on the plain port nor by nginx | `tests/test_server_settings.py` `test_b4_hsts_is_opt_in_and_only_built_in_https_sends_it` |
| HTTPS, and the exports' `Sec-Fetch-Dest` check | `main.page_or_fetch` refuses a request the browser says is for a picture, a frame or a style; browsers send the header only to a secure origin | Holds on HTTPS installs only; over plain HTTP an HTML record's picture can still log an export (A11, accepted) | `tests/test_export.py` `test_an_export_loaded_as_a_picture_is_refused`; `tests/test_costs.py` `test_96_a_tax_report_loaded_as_a_picture_is_refused` |
| The trusted proxies, and every per-address throttle, the security log and the Secure cookie | uvicorn's proxy middleware sets the client and the scheme from a trusted peer's headers; `main._client_ip` is what the sign-in, setup, share-link and feed throttles key on | `*` is the default only under Sanguity's own templates, where only nginx reaches the app and it overwrites `X-Forwarded-For`; elsewhere `127.0.0.1`. `*` with the app's port reachable lets a client pick its address and so dodge the per-address counts (the per-account ones still hold). Trusting everyone is typed to confirm, and a list leaving out the proxy the change came through is refused | `tests/test_server_settings.py` `test_k_what_the_page_wouldnt_take_is_never_taken_weaker`, `test_l_trusting_everyone_and_the_proxy_in_between` |
| Public addresses (`PUBLIC_ORIGINS`), and the host check and the cross-site check | `main._foreign_host` checks names only while some are set; `main._same_site` takes a listed origin as this site's | With none set, a DNS-rebinding page passes the cross-site check on the routes that need no sign-in (Deployment defaults); a list leaving out the page's own address is refused | `tests/test_host_check.py` `test_a_none_set_any_name_passes`, `test_c_unlisted_name_refused`, `test_e_host_guard_refuses_a_list_without_this_page` |
| Outbound proxy, and local addresses and its bypass list | `net.Proxy.bypasses`: a local address (`net.local_address`: private, loopback, link-local, 100.64.0.0/10), `localhost`, a dotless or local name, or one on the bypass list goes direct; any other name goes to the proxy, which looks it up | An address block under Outside connections can't apply to a name the proxy looks up (its help says so); a notification server on 100.64.0.0/10 is reached directly, never through the proxy with its token in plain HTTP (#1554) | `tests/test_outside.py` `test_through_the_outbound_proxy`, `test_a_notification_server_on_the_carrier_grade_range_goes_around_the_proxy` |
| Outbound proxy, and Health Links' public-address rule (`shl.ALLOW_PRIVATE`) | `shl._addresses` looks the link's host up on this server, refuses any address that isn't global (`shl._allowed`: 100.64.0.0/10 included, an IPv6 address carrying an IPv4 one judged by it), then asks the proxy for that address | A Health Link never reaches this network through the proxy. `ALLOW_PRIVATE` is a module constant, `False`, set only by the tests' own server (`tests/shl_server.py`): no setting or variable turns it on | `tests/test_shl.py` `test_http_and_private_addresses_refused_before_any_connection`, `test_ipv6_addresses_carrying_an_ipv4_address_are_judged_by_it`; `tests/test_outside.py` `test_the_proxys_help_and_the_readme_say_a_health_links_host_is_looked_up_here` |
| Outbound proxy, and "No outside connections at all", each kind's switch and the blocked hosts | `net.policy` asks `outside.refusal` before any socket is opened, proxy or not; at start, a changed `OUTBOUND_PROXY` is kept only once the proxy takes a connection (`server/__main__.py` `healthy`, `net.proxy_answers`) | The proxy carries only what the switches let through; a new proxy that doesn't answer at start is given up for the settings that last worked | `tests/test_outside.py` `test_each_kind_off_the_master_switch_and_a_blocked_host_refused_in_the_gateway`, `test_a_blocked_host_whatever_its_port_and_its_addresses` |
| A secret from the environment, and where it's sent: the proxy's password, the provider's client secret, the notification token | `outside.proxy`, `oidc.client_secret` and `notify.py` send each only to the proxy, issuer origin or server origin it was first sent to (#1553) | An admin who points one elsewhere gets no secret; `python -m server.manage secrets-rebind` binds them again | `tests/test_server_settings.py` `test_d_the_environments_proxy_password_goes_to_the_first_proxy_alone`; `tests/test_oidc.py` `test_the_client_secret_goes_to_its_issuers_origin_alone`; `tests/test_notify.py` `test_the_environment_token_goes_to_the_first_scheme_and_host_alone` |
| An update's freeze (#1598), and a run its runner took and never finished | `updater.step` leaves a run in `applying` (or one whose `taken.json` names it) to the runner, with no timeout, and `at_start` holds its freeze again after a restart; a restore that keeps today's access keeps today's run and freeze | Every write waits (503) until the run ends; `python -m server.manage update --end` is the way out (`server/manage.py:984`, `_update_end` `:713`; `server/updater.py:1113` `to_end`, `:1140` `end_by_hand`): after a typed yes it marks the run failed, lifts the freeze (a running app at its next poll), tells the updater to stand down (`cancel.json`) and clears the run's files, with one Install activity entry by the command line; never while the run showed a sign of life in the last 15 minutes, or 30 once it applies or goes back (longer than any silence of a runner at work: it writes its status every minute, through the restore and up too), its signs its start, the updater's status, the backup handed over and taken, and `started.json` (a time over a minute ahead of the server's clock left out, and said); nor once the updater has said how it ended (the app records that); nor while the folder isn't there or isn't as setup makes it, or a sign in it can't be read (never skipped) | `tests/test_updater.py` `EndByHand` |
| The notification server's address, and the local network | `settings.notify_url` takes `http://` only for a local host (`settings.local_host`, `net.local_address`) | Anywhere else it must be HTTPS; a name sent to over HTTP is resolved first and connected to at the address checked | `tests/test_notify.py` `test_https_only_unless_the_server_is_on_the_local_network` |
| Connected sources (off by default), and their routes, syncs and hosts | `settings.connected_sources` is read by `main.connected` (404 on every connections, sync and directory route) and, as the kinds "sources" and "directory", by `outside.kind_on` | Off: no route, no sync, no host of theirs contacted; what they brought is kept. `http://` to a source only with `CONNECT_ALLOW_HTTP`, an environment variable for a local test server | `tests/test_outside.py` `test_connected_sources_off_contact_nobody_and_keep_what_they_had`; `tests/test_settings.py` `test_connected_sources_start_off_and_an_upgrade_keeps_them_on_where_it_finds_them` |
| The demo profile, and share links and admins | `demo.py` makes an ordinary profile; `main.demo_remove` needs its owner, as deleting any profile (#1474) | Only its members see it and only its owner removes it; an admin it isn't shared with is told there's one, nothing of it. Share links and calendar feeds have no rule of their own for it (`share_links.py` and `calendar.py` never read the demo's mark); no test makes a link of the demo | `tests/test_first_run.py` `test_3b_only_its_members_see_the_demo_and_only_its_owner_removes_it` |
| The receiver's trusted proxies (`RECEIVER_TRUSTED_PROXIES`), and its bad-upload counts | `receiver.caller` believes `X-Forwarded-For` only from a proxy named there (none by default). The setting, as the sharing port's (`SHARING_TRUSTED_PROXIES`, `server/server_settings.py:578`), takes no list that is every address (`:369-371`) nor a network wider than an IPv4 /8 or an IPv6 /29, alone or as networks that together make one (`:335`, `:351` `_too_wide`, `:374-383`), but a private IPv6 network, inside `fc00::/7`, at any width, as the widest private IPv4 one, `10.0.0.0/8`, is taken (`:336`); an IPv6 network of IPv4 addresses, IPv4-mapped (`::ffff:0:0/96`) or NAT64's (`64:ff9b::/96`), counts as its IPv4 one, and one holding all of either as every IPv4 address (`:337`, `:340` `_as_ipv4`). A value saved before that it doesn't take now keeps the entries that pass, one by one in its order, so never more than it held, and none when none does (`:827`, `:830` `passing`, `:863` `clean`, `:873-877`); each start says in the log what's left out, what's used, and where to set it again (`:846` `left_out`, `:950-954`), and the receiver's copy is written with what's kept (`:955-956`) | Behind a named proxy a stranger's bad uploads hold up only the stranger; with none named, every upload counts by the address it comes from | `tests/test_receiver_hae.py` `test_behind_a_named_proxy_a_strangers_bad_uploads_hold_up_only_the_stranger`, `test_with_no_proxy_named_every_upload_counts_by_the_address_it_comes_from`; `tests/test_server_settings.py` `test_e_trusted_proxies_never_every_address`, `test_e2_trusted_proxies_never_a_network_wider_than_a_proxys` |
| The sharing port (`SHARING_PORT`, #1339), and every route and page | `sharing.Only` (`server/sharing.py:124`) serves only what `route_policy.SHARING` allows (`route_of`, `verdict`: `server/sharing.py:157-164`), `route_policy.pages("sharing")` (`:155`) and `robots.txt` (`:153`), and strips `Cookie` in and `Set-Cookie` out (`:134`, `:138`); behind it `main.guard` refuses anything else again by the listener's mark (`route_policy.mode_of`, `server/main.py:626`, `:633`) and `main._session` reads no cookie there (`server/main.py:806`) | Off by default. On, every other route, page, method and WebSocket is the share route's bare 404 (on an `/api/` path byte for byte a wrong token's, `server/sharing.py:117-121`), whoever's cookie comes with it, an admin's with a second factor included. Links and feeds are marked for the internet only while it's in force and opens (`server_settings.sharing_address_in_force`, `__main__.sharing_listener`'s rule), else 400; a link or feed not marked is a wrong token there; General's Check now opens the address's robots.txt in a new tab once it's on, a link, never a fetch | `tests/test_sharing_port.py` `test_only_the_listed_routes_and_files`, `test_only_refuses_whatever_the_app_behind_would_answer`, `test_a_session_cookie_is_neither_read_nor_set`, `test_every_other_route_and_page_is_refused_with_an_admin_signed_in`, `test_refused_without_a_sharing_port_in_force`, `test_whoever_may_not_make_one_learns_nothing_of_the_port`; `tests/test_server_settings.py` `test_h_links_and_feeds_are_marked_only_while_it_opens`, `test_i_the_page_is_told_the_address_in_force` |
| The sharing port's trusted proxies (`SHARING_TRUSTED_PROXIES`), and its per-address limit and the share-link and feed throttles | `sharing.Peer` (`server/sharing.py:67`) believes `X-Forwarded-For` only from a peer in the list (`server/sharing.py:56`), then drops every `X-Forwarded-*` and `Forwarded` header (`:78-79`); uvicorn's `proxy_headers` is off on that port (`server/__main__.py:239`), so `FORWARDED_ALLOW_IPS` doesn't apply there; the list is never every address (`server_settings.sharing_proxies`, `server/server_settings.py:358`) | Named, a stranger's tries hold up only the stranger; with none named, everyone a proxy in front passes on shares its address's counts | `tests/test_sharing_port.py` `test_wrong_tokens_count_by_the_address_its_trusted_proxies_name`, `test_peer_sets_the_client_and_drops_every_forwarded_header` |
| The sharing address (`SHARING_ADDRESS`), and the host check and the cross-site check on the sharing port | `main.guard` gives `_foreign_host` and `_same_site` `[SHARING_ADDRESS]` in place of `PUBLIC_ORIGINS` in sharing mode (`main.sharing_origins`, `server/main.py:380`, given at `:628-629` and `:641`); `sharing.Only` checks the host first, without a security-log line (`server/sharing.py:143`) | Its name, an IP address, a name without a dot and the network-only names pass; any other name is 400, the public addresses' included; an Origin equal to it is this site's. Without it the port isn't opened (`server/__main__.py:260-262`); in sharing mode without it every name with a dot is refused (`server/main.py:383`) | `tests/test_sharing_port.py` `test_the_host_check_takes_the_sharing_address`, `test_the_cross_site_check_takes_the_sharing_address`, `test_a_name_not_the_sharing_addresss_is_refused_unlogged`, `test_without_a_sharing_address_a_name_is_refused` |
| The sharing port's HTTPS (`SHARING_TLS`), and built-in HTTPS's certificate and HSTS | `__main__.sharing_listener` gives uvicorn the certificate only with Built-in certificate (`server/__main__.py:264`, `:238`); `sharing.sharing_app` adds `Hsts` only then, and only with `HTTPS_HSTS` on (`server/sharing.py:189-190`) | Off: plain HTTP, for a tunnel or proxy in front that serves HTTPS, and never HSTS | `tests/test_server_settings.py` `test_d_with_built_in_https_it_serves_https_and_hsts_when_on` |
| Demo mode, and the sharing port | `demo.check_sharing` (`server/demo.py:333`), first in `server_settings.start` (`server/server_settings.py:910`, before the environment is taken in) and in `main.lifespan` (`server/main.py:149`) | Demo mode doesn't start with a sharing port, in the setting in force or the environment; nothing is taken in, so taking it out (or `config reset SHARING_PORT`) clears it | `tests/test_demo_mode.py` `test_python_m_servers_first_step_refuses_it_and_takes_nothing`, `test_a_value_set_for_the_next_start_is_refused_until_reset`, `test_the_app_refuses_it_too` |
| Phone mode (`SANGUITY_PHONE=1`), and every route and page, and demo mode | `route_policy.mode_of` answers `phone` only for a request whose ASGI scope carries the mark, and a mode with no table for any other; `phone.check_install` first in `main.lifespan`; `__main__.refuse_phone_mode` first in `python -m server` | Set on a server by mistake, it opens nothing: every request is a 404 and `python -m server` doesn't start. It doesn't start with demo mode, nor on a folder with other accounts, or a server's with none yet | `tests/test_phone_mode.py` `test_without_the_mark_every_route_is_refused`, `test_python_m_server_refuses`, `test_refuses_with_demo_mode`, `test_refuses_a_folder_that_has_other_accounts`, `test_refuses_a_servers_install_with_no_account_yet` |

**Which wins when the settings file and a default disagree** (`config.lookup`, `server_settings.lookup`):

| Where a value comes from | What wins | Test |
|---|---|---|
| An install setting saved in the app (the database's settings) | The saved value, else the default; with `SANGUITY_SAVED_SETTINGS=off`, the default, for as long as it's set (the way back in when a saved value locks everyone out) | `tests/test_settings.py` `test_command_line_shows_and_resets_server_settings`, `test_saved_settings_off_lets_a_locked_out_install_back_in` |
| A setting that needs a restart (`data/server-settings.json`) | The file's good values as this process started, else the default; values being tried that don't come up healthy fall back to the last good ones | `tests/test_server_settings.py` `test_b_each_applies_after_a_restart`, `test_e_a_pending_value_that_fails_falls_back` |
| The environment | Taken into the settings once, on the first start of a version, then ignored with a warning; a value past the page's bounds is taken as the nearest bound, never weaker | `tests/test_settings.py` `test_the_environment_is_taken_in_once`, `test_a_value_set_past_what_the_page_takes_is_never_taken_weaker`; `tests/test_server_settings.py` `test_c_the_environment_taken_in_once` |
| The opt-in environment-managed ones (`OIDC_*`, `NOTIFY_TOKEN`, `OUTBOUND_PROXY_PASSWORD`, each or its `_FILE`) | The environment's, while it's set, locked on the page (`config.managed`) | `tests/test_oidc.py` `test_the_environment_may_manage_the_provider_opt_in` |

**A missing or unreadable setting**: what each does, and whether it refuses rather than opens:

| Case | What happens | Test |
|---|---|---|
| The saved settings can't be read (the database busy past its timeout, or briefly missing) | The values last read are kept (`settings.saved_values`). With none read yet, only `settings.STRICTEST`'s refuse: Sign-in rules' eight (profiles by admins only, the longest passwords, the fewest tries, the shortest fresh check and one-time password), and the sign-ins' lengths end none (`settings.ENDS_NONE`: a sign-in's days and idle sign-out at their defaults, the longest and off, and no shorter limit without a second factor, #1735), the Secure cookie excepted (below); every other install setting is at its default meanwhile, except that no outside connection is made at all, said once in the log and on Outside connections (#1718), and the daily activity clean-up reads `activity.days` from the database itself as it runs (#1735). A saved row that doesn't read back is said once in the log by its name, never its value, and is read the same way for what's in force and for what config show, the pages and a change compare with (`settings._read_rows`, #1735): one of `settings.STRICTEST`'s takes its strictest value (Sign-in rules' limits, "No outside connections at all" on, and each kind of outside connection off, #1735), Blocked hosts keeps the hosts that still pass, and a Blocked hosts row that isn't a list turns "No outside connections at all" on; a sign-in length takes its value in `settings.ENDS_NONE` or its default, ending none; `activity.days` stops the daily clean-up until it's saved again, never its default's 365 deleting for good what an admin kept longer; every other one takes its default until it's saved again, which puts the row right even with the value in force, and config reset or resetting its section takes it away. The Secure cookie is the one exception to none being signed out, accepted: saved as Always behind a proxy that doesn't say HTTPS, a row that doesn't read back (or a first read that fails) puts auto in force, and sign-ins aren't found until it reads again; a bad row needs write access to the database, a failed first read clears itself, and taking both cookies' names would give up what `__Host-` protects | `tests/test_settings.py` `test_a_saved_settings_read_error_fails_closed`, `test_a_saved_value_that_doesnt_read_back_never_falls_to_its_default`, `test_an_outside_kind_saved_off_stays_off_when_its_row_doesnt_read_back`, `test_a_switch_whose_row_doesnt_read_back_is_shown_and_saved_as_in_force`, `test_config_reset_takes_away_a_row_that_doesnt_read_back`, `test_every_saved_row_that_doesnt_read_back_is_said_once`, `test_the_activity_clean_up_waits_while_its_days_dont_read_back`, `test_the_activity_clean_up_goes_by_the_days_saved_now`, `test_a_section_reset_takes_away_a_row_that_doesnt_read_back`, `test_a_sign_ins_length_that_doesnt_read_back_ends_no_sign_in`, `test_a_blocked_hosts_row_that_isnt_a_list_stops_every_outside_connection`; `tests/test_outside.py` `test_unreadable_saved_settings_never_lift_a_block_or_the_master_switch`; `tests/test_oidc.py` `test_the_sign_in_page_while_the_saved_settings_cant_be_read`, `test_the_sign_in_page_when_the_providers_switch_doesnt_read_back` |
| A secret bound where this install's keys can't read the binding | Refuses: it's sent nowhere, said once in the log | `tests/test_oidc.py` `test_an_environments_secret_bound_where_the_keys_cant_read_isnt_sent`; `tests/test_server_settings.py` `test_d_the_environments_proxy_password_first_bound_beside_a_write_and_unreadable` |
| The sign-in provider can't be reached while Sign in with OIDC only is on | Refuses: no sign-in falls back to a password or a passkey on its own | `tests/test_oidc.py` `test_turning_the_provider_off_under_oidc_only_says_what_happens` |
| `data/server-settings.json` can't be read | Refuses (#1713): a running server keeps the last good values and refuses a change and Restart now until it can be read; a server starting with no good copy refuses to start, saying why (`server_settings.start`). Another process (the command line, a development server) uses the defaults then (A12) | `tests/test_server_settings.py` `test_g_an_unreadable_file_never_loosens_them`, `test_g_the_file` |
| An environment-managed `OIDC_ONLY_FILE`, `OIDC_ISSUER_FILE` or `OIDC_CLIENT_ID_FILE` that's empty or can't be read, or an `OIDC_ONLY`, issuer or client ID the page wouldn't take | Refuses (#1714): OIDC only stays on; an issuer or client ID file keeps the value last read, else the provider is off for signing in while passwords are still refused, the sign-in page naming the variable (`config.managed_state`). A blank `OIDC_ISSUER` counts as unset (A14) | `tests/test_oidc.py` `test_a_named_file_that_cant_be_read_never_lets_passwords_back_in`, `test_a_value_that_fails_its_check_or_an_empty_file_never_lets_passwords_back_in` |
| The receiver's secrets file can't be read | Refuses (#1712): the secrets read last stay in force, and with none read yet every upload is refused, never the retired shared secret; a file deleted after it existed is A13 | `tests/test_receiver_hae.py` `test_an_unreadable_secrets_file_refuses_the_retired_shared_secret` |
| The sharing port set without its address, or with Built-in certificate and no certificate (the page refuses both; the environment or a reset can leave them so) | Refuses: the port isn't opened, and the log says why (`server/__main__.py:260-266`); the app's own port starts as before | `tests/test_server_settings.py` `test_b_not_opened_without_its_address_or_its_certificate` |

### What writing these found (0.3.7)

Eight gaps turned up while these sections and the features' below were written and reviewed (#1343, #1471), all
fixed, with their tests:

1. Built-in HTTPS timed no request body, so connections holding a head with no body could fill its cap: fixed in
   #1640 (`tests/test_server_settings.py` `test_b9_built_in_https_closes_a_body_that_stops_arriving_and_aborts_a_connection_past_the_cap`).
2. The question asked before cutting the provider off under OIDC only said a passkey still signs in: fixed in #1711
   (`tests/test_oidc.py` `test_turning_the_provider_off_under_oidc_only_says_what_happens`).
3. An unreadable receiver secrets file let the retired shared secret in: fixed in #1712
   (`tests/test_receiver_hae.py` `test_an_unreadable_secrets_file_refuses_the_retired_shared_secret`; A13 remains).
4. An unreadable `server-settings.json` put the defaults in force, dropping the outbound proxy: fixed in #1713
   (`tests/test_server_settings.py` `test_g_an_unreadable_file_never_loosens_them`; A12 remains).
5. An unreadable `OIDC_ONLY_FILE` or `OIDC_ISSUER_FILE` let passwords sign in again: fixed in #1714
   (`tests/test_oidc.py` `test_a_named_file_that_cant_be_read_never_lets_passwords_back_in`; A14 remains).
6. "No `innerHTML` in `www/js`" had no test of its own: `tests/test_firm_rules.py` holds it now (#1341,
   `test_no_markup_from_a_string_in_the_pages_scripts`).
7. Saved settings that can't be read before any were read put every install setting but Sign-in rules' at its
   default, so "No outside connections at all" and the blocked hosts didn't hold meanwhile: fixed in #1718
   (`tests/test_outside.py` `test_unreadable_saved_settings_never_lift_a_block_or_the_master_switch`).
8. Blocking the sign-in provider's host under Sign in with OIDC only locked everyone out without the question the
   switches ask: fixed in #1719 (`tests/test_oidc.py` `test_blocking_the_providers_host_under_oidc_only_is_asked_first`;
   A15 remains).

## Fixes made in #203

Each has a test.

| Fix | ASVS | Change | Test |
|---|---|---|---|
| No access log in nginx | 7.1.1, 7.1.2, 8.1.3, 13.1.3 | `nginx.conf` sets `access_log off` for the whole server, as the released image already did (`docker/nginx-main.conf`) and as the app does (uvicorn's access log is off). Sign-ins, refusals and every view of a record stay in the app's security log and each profile's activity. Its error log, which writes a refused or failed request's line, is off for the locations whose address carries a token, a sign-in code or a file's name: the calendar feed, a share link's view, an upload's file and `/connect/return` (#1188). | `tests/test_security_refresh.py` `Nginx.test_no_access_log`, `Nginx.test_no_error_log_of_a_request_line_with_a_token`; `deploy/check.py` |
| A working token isn't shut out by others' wrong ones | 2.2.1, 11.1.4 | `POST /api/share/view` and the calendar feed look the token up first. A token that opens something is served whatever its address's count of wrong ones (it still counts toward its own link's or feed's allowance); a wrong one from a waiting address still waits. With 256-bit tokens, slowing guesses at the address protects nothing a working token could be denied for. | `tests/test_share_links.py` `test_throttled`, `tests/test_calendar.py` `test_wrong_tokens_are_throttled` |
| Errors logged without their message | 7.1.2, 7.4.1 | `main.QuietTracebacks` on the `sanguity` loggers (imports, pulls, backups, importers) and on uvicorn's error log (an error in a request): each exception is logged with its type and where it happened (file, line, function, the line of code), never its message or its cause's. The person is still told why an import failed, encrypted in `jobs.message`. The watch receiver logs an upload it can't fold in, a save that fails and an error answering by the exception's type and line only, never a traceback or the message, which can quote the upload's values (#592, `receiver.quiet`). | `QuietLogs` in `tests/test_security_refresh.py`, including a real failed import whose file name stays out of the log; `QuietLog` in `tests/test_receiver_hae.py` |
| Every route listed with what it needs | 4.1.3, 4.2.1, 13.1.4 | A test of every API route's session dependency and the least role its `need()` checks; a new route fails it until it is added there and to the table above. CONTRIBUTING says so. | `Routes` in `tests/test_security_refresh.py` |
| Every column encrypted or plain on purpose | 6.1.1, 8.3.4 | A test that every text column of every table is in `atrest.FIELDS` or listed as plain with why, and that the settings kept in plain text are the reviewed ones (how things look, dates, units, the guide's state, the install's sync rules). | `AtRest` in `tests/test_security_refresh.py` |

## Fixes made

The Phase 1 fixes. Each has a test in `tests/test_api.py` or `tests/browser_check.py`.

| Fix | ASVS | Change |
|---|---|---|
| Security event log | 7.1.3, 7.1.4, 7.2.1, 7.2.2, 2.8.5 | Each security event becomes one JSON line on the app's output, so `docker compose logs app` shows it. The events: sign-ins and how they were made, failed passwords, codes, recovery codes and passkeys, a reused authenticator code, throttled tries, a wrong password when re-checked, refused access to a profile or an admin route, refused cross-site requests, and (since #47) a refused share-link token. The lines never hold a password, code or token. They name a username only when it matches an account, because a name that matches none may be a password typed into the wrong field. JSON encoding means a username can't add lines to the log (`main._audit`). |
| No inline script | 14.4.3, 5.3.3 | The pages' CSP is `script-src 'self'`, without `'unsafe-inline'`. The dev server sends the same CSP (`main.PAGE_CSP`), and a test checks that it matches `nginx.conf`. The browser check runs every page under the real CSP and expects no violations. |
| One-time passwords expire | 2.3.1 | A one-time password from an admin stops working after `TEMP_PASSWORD_DAYS` (7 days by default). Schema version 7 adds `users.temp_pw_expires`. |
| `__Host-` session cookie | 3.4.4 | Over HTTPS the session cookie is `__Host-sg_session`. Plain HTTP can't use the prefix, so there it stays `sg_session`. Since #1560, each request reads only the cookie for how it arrived (never a plain `sg_session` over HTTPS), and an HTTPS sign-in removes any plain cookie and deletes its session row. |
| API answers download | 14.4.2 | Every `/api/` answer that doesn't set its own carries `Content-Disposition: attachment; filename="api.json"`. Documents say `inline`. |
| Zip size limit | 12.1.2 | `server.manage import` refuses an export zip that unpacks to more than 100,000 files or 16 GB, before writing anything. |

## Issues filed

All five are in the Phase 1 milestone.

- #74 Pepper password hashes and strengthen recovery codes (2.4.5, 2.6.2): fixed; the pepper is kept encrypted with the data key, and recovery codes stay 8 characters, now salted
- #75 Second factor for admin actions (4.3.1, 4.3.3): done, admins need a second factor (a one-person install is exempt) and a fresh check before the most powerful actions
- #76 Decide session lifetime defaults (3.3.2): decided, see [Accepted deviations](#accepted-deviations)
- #77 Automatic dependency updates, and an update path that pulls patched images (14.2.1): done, see 14.2.1
- #78 Confirm or change the accepted ASVS deviations (2.1.1, 6.4.2, 8.1.4, 9.1.1, 9.2.2, 14.4.5): decided, see [Accepted deviations](#accepted-deviations)

## Accepted deviations

Decided by the owner in #78, and for 3.3.2 in #76:

| # | Decision | Why |
|---|---|---|
| 2.1.1 | Changed (2026-12-06): 12 characters, or 8 with a second factor | ASVS's 12, as Login.gov asks; NIST SP 800-63B-4's 15 for a password alone was too much for a first user setting up. An admin can raise it (Settings → Install → Accounts and sign-in), and the getting-started guide offers two-factor sign-in. A short password must be replaced if the second factor is removed. |
| 6.4.2 | Accepted; the README documents keeping the key in a secret store | A vault or HSM is unusual on a home server. `SANGUITY_KEY_FILE` can name a Docker/Podman secret or a systemd credential, since those are files too. |
| 3.3.2 | Changed (#76): 12 hours without a second factor; 30 days with one, and no idle limit, accepted | On a shared household tablet, signing in again every 12 hours or after 30 idle minutes would be constant friction. A second factor stops a stolen password, so long sessions are kept for accounts that have one; password-only accounts get the 12 hours ASVS asks for. All three limits can be changed in Settings → Install → Accounts and sign-in → Sign-in rules. |
| 8.1.4 | Changed: admins see bursts of failed sign-ins | `alerts.py`, `/api/security/notice`, shown over Settings → Install. Per-endpoint rate limits for signed-in requests stay out of scope. |
| 9.1.1, 9.2.1–9.2.2, 14.4.5 | Accepted: HTTPS is the proxy's; plus a plain-HTTP warning and proxy guidance | The pages warn when opened over plain HTTP from outside the home network or a tailnet; the README covers the Secure sign-in cookie and HSTS at the proxy. Built-in HTTPS (#1159) sends HSTS when its opt-in setting is on (#1177). nginx to the app stays on the compose network. |

Found in #203, each low, and accepted for the reason given:

| # | What | Why it's accepted |
|---|---|---|
| A1 (9.1.1) | Health Auto Export sends the profile's secret itself (`Authorization: Bearer`), since it can add a header but not sign; the default upload address is plain HTTP on `RECEIVER_PORT`. Someone who can read that traffic could send uploads to the profile. Health Connect signs each upload instead, so its secret never travels. | The same decision as 9.1.1: HTTPS is the proxy's. The receiver can sit behind your HTTPS proxy, and `WATCH_UPLOAD_URL` then gives the phone that address (README, Phone and watch). An upload can only add watch data to that one profile; it reads nothing back. Making a new secret on the Sources page stops the old one at once. |
| A2 (4.1.3) | An admin who isn't a member still sees two things about profiles: on Settings → Outside connections, the host of each SMART Health Link and connected source a profile contacted (which can say where someone is treated), and in lab-name matches, the lab names confirmed on imports and who confirmed them. | Both are install-wide controls that are the admin's job: every outside contact must be visible to whoever answers for the install (#59, #97), and lab-name matches are the admins' to change or remove (#23; since #927 a review's applies to its own profile only). Neither shows a result, a record or a document. The matches for every profile (an admin's, from before #927) are on each profile's Lab name matches card (#1114): an admin sees them all there; a member who isn't an admin sees only those that file that profile's own saved results (`labmap.every_filing`), so no test name from another profile's records reaches them, and never who made them. |
| A3 (6.1.1) | A connection's source name and FHIR address (`connections.source`, `issuer`, `fhir_base`) are plain in the database, so a copy of it without the key says which profile connects to which configured source. | They copy the admin's vendor setting (`smart_clients`), which is install configuration and plain for the same reason as usernames and profile names: the server looks connections up by it. The patient id, tokens, errors and everything pulled are encrypted. |
| A4 (4.1.3) | A viewer could change the visit summary's questions draft, which was shared by everyone the profile is shared with. | **Fixed (#219):** each person keeps their own draft per profile (`summary_drafts`, encrypted), gone with their access, so no one's questions replace someone else's. Schema step 31 moved each shared draft once: to whoever kept it last and, unless that was a viewer, to the profile's owners and editors too; a viewer never gets someone else's. `tests/test_summary.py` `SharedDraftMoves`. Since schema step 68 (#1668, visit-prep 5) each draft is its writer's private visit prep item, and the drafts' table and route are gone (`tests/test_visitprep.py` `DraftsMoved`). |
| A5 (8.2.2, 8.2.3) | Offline records (#56), when someone turns them on for a device, are a plain copy of one profile's records in that browser's cache. If the session is ended elsewhere (signed out on another device, account disabled) while the phone stays offline, the copy stays until the sign-in's own end time. | Explained in `www/js/pwa.js` and in Settings → This device: the key would have to sit beside the copy to open it offline. The copy is deleted on sign-out, on reaching the sign-in page, at the sign-in's end (even offline), on any 401, when the option is turned off, and as soon as a page hears from the server that the profile isn't the person's any more: removed from it, left, or deleted (#591, `SgOffline.still`). Off by default; Settings → This device says to leave it off on a shared device. |
| A6 (8.2.2) | The lab series picked on Labs, by name, stayed in the browser's `localStorage` after sign-out (as Phase 1 recorded for view preferences). | **Fixed (#220):** on sign-out and on reaching the sign-in or setup page, the picked names (`sel`), and those switched between chart and table (`labTable`), are taken out of every saved view (`ht-state:*`, `www/js/pwa.js` `forgetPicks`); the period, tab and kinds stay. browser_check signs out and finds none left. |
| A7 (4.2.2) | `GET /api/profiles/{id}/connect/start?source=...` changed state (a pending sign-in, and a request to the vendor's discovery address) without the `X-Sanguity` check, since a page navigated to it. | **Removed (#1485):** no page used it (Sources starts a sign-in with the `POST`, which the CSRF check covers), and its refusal sent its words back to Sources as `?problem=`, which the page showed as its own warning, so any link could. `tests/test_connections.py` `test_no_get_start`. |
| A8 (5.3.3) | An HTML record (a portal message, a Health Link's attachment) opened with **Open in new tab** could send that tab elsewhere with a `<meta http-equiv="refresh">`. | **Fixed (#221):** HTML records are served with `sandbox allow-same-origin` added to their CSP (`main.HTML_SANDBOX`), the same sandbox as the app's panel frame, so a refresh is refused in a tab of its own too; PDFs and pictures are served without it, so they still open. `tests/test_api.py` `test_html_record_loads_its_own_pictures_and_styles`, and browser_check opens a record with a refresh in its own tab. |
| A9 (5.2.6, 12.6.1) | An editor who confirms a SMART Health Link makes the server fetch from the host the link names, which can be any public HTTPS host. | That is what a Health Link is. Only after confirming, and only the hosts the page named (another host the link names is named and confirmed
first, #919); HTTPS only, public addresses only (loopback, private, link-local and reserved addresses refused, the address checked and then connected to), redirects only on the same host, size and file caps (`config.SHL_*`); each contact is recorded with its host in the profile's activity and the outside-connections view. |
| A10 (12.1.1, 11.1.4) | The watch receiver read an upload's body (up to 32 MB) before checking its signature, with no limit on tries. | **Fixed (#222):** an upload with neither `X-Signature` nor `Authorization: Bearer` is answered 401 at once, and a bearer secret is checked, before any of the body is read; after `BAD_FREE` (10) bad signatures or secrets in 15 minutes an address gets 429 with `Retry-After` for its signed uploads, unread, the wait doubling from 30 seconds up to 15 minutes (`watch/receiver.py` `BadSignatures`, the app's `security.Throttle`). A right bearer secret is known before the body, so it's never held up; a signed upload from a waiting address waits too, since only reading its body could tell it apart. `tests/test_receiver_hae.py` `test_unsigned_refused_before_reading_its_body`, `test_bad_signatures_slow_the_address`. **#1221:** at most `PREAUTH_READS` (4) signed bodies are read at once before their signature is checked (more: 503, saying why), a connection silent for 30 seconds is closed, and an unchecked body averaging under 16 KB a second after those 30 seconds is answered 408 and closed, however steadily it trickles, and a signed body that never arrives whole (too slow, silent, or ended by its caller) counts as a bad signature for its address. So the memory unchecked uploads take is bounded (four 32 MB bodies at most). What remains: one address sending 16 KB a second on each of four connections (bodies over about 7 MB, so fewer than 10 end in any 15 minutes), or about eight addresses sending nothing, can keep the four reads busy and signed uploads answered 503 for as long as they keep at it; uploads with a bearer secret are never held up; wrong bearer secrets are counted apart (429 past `BAD_FREE`) and never hold up a signed upload; behind a reverse proxy named in `RECEIVER_TRUSTED_PROXIES` (never every address, nor a network wider than an IPv4 /8 or an IPv6 /29 but a private IPv6 one: `server/server_settings.py:387` `receiver_proxies`, `:356` `_published_proxies`, `:369-383`) an address is the one its `X-Forwarded-For` says the proxy saw, so a stranger's bad uploads hold up only the stranger; none named (the default), the peer's, as before. `test_a_flood_of_unchecked_bodies_is_answered_503`, `test_a_slow_sender_is_cut_off`, `test_a_trickling_sender_is_cut_off_by_the_overall_deadline`, `test_an_unchecked_body_that_never_arrives_whole_counts_as_a_bad_try`, `test_a_silent_upload_counts_as_a_bad_try`, `test_behind_a_named_proxy_a_strangers_bad_uploads_hold_up_only_the_stranger`, `test_wrong_bearer_secrets_counted_apart_from_signed_uploads`. |
| A11 (5.3.3, 7.3.3) | Browsers send `Sec-Fetch-Dest` only to a secure origin (HTTPS, or localhost), so on a plain-HTTP install (the README's default `http://<machine>:8730`) `main.page_or_fetch` has nothing to read: an imported HTML record's picture pointing at Export everything or the tax-year report (`<img src="…/export">`), opened by someone who can export, still adds an export entry to the profile's activity log in their name. And on any install, a link clicked inside an HTML record opened in a tab of its own arrives as a page (`document`) and is answered. | No data leaves: the zip goes to the person's own browser as a picture it can't show, and each such entry costs only an export plan. A request that doesn't say what it's for is answered as before, since refusing it would break exports from older browsers, scripts and every plain-HTTP install. A link clicked in a record is the person's own doing and its download is real, so its entry is true. HTTPS behind a proxy (9.1.1) closes the first case (#1484). |
| A12 (14.1.3) | A process other than the server's (`python -m server.manage`, or a development `uvicorn server.main:app`) that finds `server-settings.json` unreadable without having read it well before uses the defaults (#1713). | The Docker images run `python -m server`, which refuses to start then; the command line uses those values only to show or change settings (and `config reset --all` is the way back), and a development server isn't a deployment. |
| A13 (2.10.1) | A receiver secrets file that's deleted after it existed lets the install's retired shared secret (`auth/watch_secret`, slot "") upload again, since no secrets file at all is how an install from before #46 looks (#1712). | Deleting it needs write access to `WATCH_DIR/keys/`, which is the app's and the receiver's alone and already holds every profile's secret; the app writes the file again at its next start and with every secret change, and an unreadable one fails closed. |
| A14 (14.1.3) | A blank `OIDC_ISSUER` (or `OIDC_CLIENT_ID`) in the environment counts as unset: the page's value is used, and with no provider set up at all, Sign in with OIDC only doesn't apply (#1714's review). | The existing design (#1158): a variable left blank in a template is no value, as for every managed variable; only one that's set and fails its check, or a `_FILE` that's empty or can't be read, fails closed. |
| A15 (4.1.3) | Under Sign in with OIDC only, a Blocked hosts change is asked first only where it covers a host of the provider's as written or as an address (#1719): a block of the address the issuer's name resolves to, and, after a restart before anyone has signed in, of a token endpoint's or JWKS's host other than the issuer's (not known until discovery is read), locks everyone out unasked. | Knowing them would take a DNS lookup or a discovery request from the confirmation itself, an outside contact an admin didn't ask for; both are refused at the gateway as any block is, the sign-in page says so, and `python -m server.manage oidc-only off` or `config set outside.blocked` is the way back. |

## Follow-ups

Not opened as issues; written up here for the owner to file or drop:

1. **A visit summary questions draft per person.** Done in #219: each person's own draft (`summary_drafts`), the shared
   one moved to owners and editors only (and to the viewer who kept it last, if one did), so a viewer's questions never
   replace someone else's (A4). Since #1668 (schema step 68) each is its writer's private visit prep item.
2. **Clear picked lab names at sign-out.** Done in #220: on sign-out or on reaching the sign-in page, `sel` (and `labTable`, the labs shown as a table) is removed
   from every `ht-state:*` entry in `localStorage`, the other view preferences kept; none of browser_check's checks
   relied on a selection surviving that (A6).
3. **No refresh in served HTML.** Done in #221: HTML records are served with `sandbox allow-same-origin` added to
   their CSP (HTML only: it would stop PDFs rendering), so a record opened in its own tab can't move it (A8).
4. **The receiver refuses unsigned uploads before reading them.** Done in #222: 401 at once when there's neither an
   `X-Signature` nor an `Authorization: Bearer` header, and an address waits after repeated bad signatures (A10).

## Deployment defaults

- **nginx headers** (`nginx.conf`): the pages are sent with `Cache-Control: no-store`, `X-Robots-Tag: noindex`,
  `nosniff`, `Referrer-Policy: no-referrer` and `X-Frame-Options: DENY`. They also get a CSP with
  `default-src 'self'`, `script-src 'self'`, `object-src 'none'`, `base-uri 'none'` and `frame-ancestors 'none'`.
  `style-src` still allows `'unsafe-inline'`, because the charts set inline styles; that can't run script.
  `server_tokens off` hides the nginx version. Only the pages, `css/`, `js/`, `icons/`, the manifest, the service
  worker, `/connect/return` and `/api/` are served; everything else is a 404. nginx doesn't send HSTS, because it speaks
  plain HTTP and HTTPS is your proxy's job (Accepted; the README says how to turn it on at the proxy). Built-in HTTPS
  (#1159) sends it only when its HSTS setting is on (#1177: off by default, since it holds the whole host name,
  its plain-http port included, to HTTPS for a year).
- **No access log** (#203): nginx writes none, in the `compose.yaml` install and the released image alike, and the
  app's own (uvicorn's) is off. The app's security log and each profile's activity say who signed in, what was
  refused and who viewed what.
- **Request sizes:** `/api/` bodies are capped at 64 KB, except one file of an upload (`PUT
  /api/profiles/{id}/uploads/{id}/files`: up to 4 GB at nginx, passed on as it arrives; the app enforces
  `UPLOAD_MAX_FILE_MB`, `UPLOAD_MAX_TOTAL_MB` and `UPLOAD_MAX_FILES`), a photo for a journal entry or one of an
  insurance card (25 MB at nginx), a text recognition language file an admin imports (65 MB at nginx; the app
  refuses one over 64 MB), and the share-link view and calendar feed, capped at 1 KB.
- **Routes with no session:** `POST /api/share/view` (only POST is passed on) and the calendar feed (only GET and
  HEAD) have their own `location`s, which drop the `Cookie` header, so neither can be reached with a session.
- **Cookie flags behind a reverse proxy:**
  - The session cookie is HttpOnly, SameSite=Strict and `Path=/`, and gets the `__Host-` prefix over HTTPS.
  - Secure is set when the request came over HTTPS. The app learns that from `X-Forwarded-Proto`, which nginx
    passes on from your proxy, or uses its own scheme. An admin can force it on (Always) or off (Never) in
    **Settings → Install → Accounts and sign-in → Sign-in rules** (the Secure cookie, #1158; a change that could sign people
    out or send the cookie unencrypted is asked about first). `COOKIE_SECURE` in the environment is taken in once on upgrade, then ignored.
  - A client can send `X-Forwarded-Proto` itself when there's no proxy in front. That can only change its own
    cookie, never anyone else's.
  - The device cookie (`sg_device`) only separates one browser's sign-in tries from other people's; it's sent
    only to `/api/login` and lets nobody in.
- **Connected sources are off by default** (#1096): behind the install setting `experimental.connectedSources`
  (`CONNECTED_SOURCES` in the environment is taken in once on upgrade, then ignored: #1158). Off, the server refuses every connections, sync and directory route
  (404, after the sign-in's own checks), runs no sync or directory update, and the outside gateway allows none of their
  hosts (`settings.connected_sources()`, one rule); connections and what they pulled are kept, and, while off, no page, menu or the README shows or names them (#1442).
- **`PUBLIC_ORIGINS` and `X-Forwarded-Host`:**
  - These widen which `Origin` the CSRF check accepts (`main._same_site`), and give the address shown for the app in
    a calendar event, the phone's upload address and a connected source's return address.
  - The check's real strength is the `X-Sanguity` header. A cross-site page can't send it without a CORS
    preflight, and the app never grants one.
  - A client that forges `X-Forwarded-Host` only affects its own requests and answers.
  - Built-in HTTPS (#1518), reached by clients directly, drops `X-Forwarded-Host`, `-Proto` and `-For` before the
    app sees them (`https_guard.ToBase`), and sets nginx's security headers on every answer, refusals too (#1587).
  - DNS rebinding (#1064): with public addresses set, a request whose Host or `X-Forwarded-Host` is a name that
    isn't one of the server's (the public addresses' names, localhost, a dotless name, `.local`, `.lan`, `.home`,
    `.home.arpa`, `.internal`) is refused on every route and logged (`main._foreign_host`); IP addresses always pass.
    With none set, a rebinding page still passes the cross-site check on routes that need no sign-in (sign-in
    guessing, throttled, with no cookie).
  - Passkeys take the site name from the browser's own `Origin`, and the browser checks that against the
    passkey.
- **Trusting a proxy's client addresses:**
  - nginx replaces `X-Forwarded-For` with the address of the connection itself (`$remote_addr`). uvicorn trusts
    that header from the compose network only, where nginx is the only thing that can reach the app (no published
    port). Which proxies are trusted is the **Trusted proxies** setting, **Settings → Install → General → Host**
    (`FORWARDED_ALLOW_IPS` in the environment seeds it once; the default is `*` under Sanguity's templates, else
    `127.0.0.1`).
  - Behind your own proxy, every visitor therefore shares the proxy's address. The sign-in throttle allows for
    that: browsers that have signed in before are counted on their own. Since #203, a share link or calendar feed
    that works is never refused because of other people's wrong tokens from that address.
  - `nginx.conf` shows how to trust a specific proxy with `set_real_ip_from`. Trusting a whole range that clients
    can reach would let them pick their own address, and so dodge the throttles.
- **Update path:** `git pull && docker compose pull --ignore-buildable && docker compose build --pull && docker
  compose up -d`, at least monthly (README). Python packages are pinned with hashes, and Dependabot proposes updates
  weekly for them, the images and the GitHub Actions (#77).
- **Containers:**
  - The app, nginx and the watch receiver run as unprivileged users on read-only filesystems, with only `/tmp`
    writable, in memory: an import's decrypted copy of its upload is there, never on a disk, and nginx doesn't spill
    answers to its temporary files (#592). An upload too large for the app's `/tmp` is refused before it's decrypted.
  - The app has no published port; the receiver's is `RECEIVER_PORT`.
  - The key file is mounted read-only, apart from the data and the backups.
  - The app sees the watch receiver's folder read-only (#227: its databases and archived uploads go in backups); it
    writes only `keys/` there (the receiver's secrets, and a restore's data for the receiver to take). The receiver
    sees nothing of the app's. TrueNAS's app library mounts the whole dataset writable (deploy/README.md).
  - Every service drops every Linux capability and can't gain one (`cap_drop: [ALL]`, `no-new-privileges`); only
    setup, which runs as root to make the folders and hand what it writes to `PUID:PGID`, keeps `CHOWN`,
    `DAC_OVERRIDE` and `FOWNER`, and it refuses `PUID` 0 (group 0 is allowed). In `compose.release.yaml` and the
    CasaOS and TrueNAS templates, nginx sees only the data folder's `web/`, read-only, never the database or the
    profiles' files (#1548; `deploy/check.py` checks every template). The all-in-one container stops before writing
    anything when `/data` or the key's folder isn't mounted, so records and the key can't be left inside a container
    an update replaces (#1539). Tests: `tests/test_first_run.py` `test_5_setup_refuses_root_for_puid_but_allows_group_0`,
    `test_7_the_all_in_one_container_stops_without_its_data_or_key_mounted`; `tests/test_server_settings.py`
    `test_b1_nginx_is_given_the_url_base_alone_in_a_folder_of_its_own`.
  - Built-in HTTPS (#1159, opt-in, its own port) stands in for nginx where clients reach the app directly: nginx's
    caps and methods per route (`https_guard.Limits`, #1177), its security headers on every answer, refusals too
    (#1587), no forwarded header believed (#1518), listening only once the app's start-up is done (#1576), a request
    head within 60 seconds (#1519), a request body closed once it stops arriving for 60 seconds, and at most 1,024
    connections, one past them closed as it's made, without an answer (#1640). Tests: `tests/test_server_settings.py`
    `test_b8_built_in_https_closes_an_unfinished_request_head_and_caps_connections`,
    `test_b9_built_in_https_closes_a_body_that_stops_arriving_and_aborts_a_connection_past_the_cap`,
    `test_b6_every_https_answer_has_nginxs_headers`.
  - API docs and OpenAPI are switched off, and uvicorn sends no `Server` header.

## V2 Authentication

| # | Requirement | Result | Why / where |
|---|---|---|---|
| 2.1.1 | Passwords at least 12 characters | Met | 12 characters (`PASSWORD_MIN_LENGTH`, an admin may raise it), or 8 with two-factor sign-in on, per NIST SP 800-63B (`config.PASSWORD_MIN_LENGTH_2FA`). If the second factor goes, a short password must be replaced (`accounts.short_password_check`). |
| 2.1.2 | Passwords of 64+ characters allowed, at most 128 | Met | Up to 256 (`config.PASSWORD_MAX`). |
| 2.1.3 | No truncation | Met | New passwords over 256 are refused, not cut. Sign-in cuts at 256, which no stored password exceeds. |
| 2.1.4 | Any printable Unicode allowed | Met | No character rules (`security.password_problem`). |
| 2.1.5 | Users can change their password | Met | `POST /api/me/password`. |
| 2.1.6 | Change needs the current password | Met | `main.change_password`, throttled. |
| 2.1.7 | Breached passwords refused | Met | About 500,000 breached passwords, offline, also matched without spaces or digits added at the ends (`security.BREACHED`, `_variants`). Passwords built from the username or "Sanguity" are refused too. |
| 2.1.8 | Strength meter | Met | The new-password field says the minimum and suggests a few unrelated words. Refused passwords get a reason. |
| 2.1.9 | No composition rules | Met | Length, breached list and repetition only. |
| 2.1.10 | No forced rotation or password history | Met | None. |
| 2.1.11 | Paste and password managers work | Met | Nothing blocks pasting. Fields have `autocomplete="current-password"`, `new-password` and `one-time-code`. |
| 2.1.12 | Can show the password | Met | Browsers' own reveal controls work. Nothing hides them. |
| 2.2.1 | Anti-automation against guessing | Met; **Fixed (#203)** for share links and feeds | `security.Throttle`: per account and address (5 free tries), per address (20), per account (30), then waits that double up to 15 minutes. Browsers that signed in before are counted on their own, so strangers can't lock an owner out: at the password, a passkey and the sign-in provider's return; a passkey's answer or a provider's return whose state matches nothing isn't counted, and the fresh check's passkey counts on its account (#1187). The password a signed-in session is asked for is throttled the same way, per account and address (5) and per account (30, #931). A password is counted before it's checked, and taken back when right, so tries sent together get no more than the free ones (#1213). Per account there is also a hard stop at 100 wrong ones in any hour, the first included, lifted by time (no admin needed): one account guessed at from ever-changing addresses gets at most 100 wrong passwords checked an hour at sign-in (2,400 a day; it was 102 an hour without the stop), and a session signed in to it as many on its own count. A browser that signed in to the account before still gets in while the stop holds; a new browser waits until the guessing has stopped for an hour, so a stranger who keeps up about 100 wrong passwords an hour at the account keeps every new browser out for as long as they keep it up (a restart of the app clears the counts) (`tests/test_api.py` `test_one_account_guessed_at_from_ever_changing_addresses_gets_no_more_than_100_wrong_passwords_an_hour`). Two-factor tickets die after 5 wrong codes, and an account's authenticator codes stop working after 100 wrong ones since its last right one (#928, NIST SP 800-63B: a right one refused too) until a recovery code is used or an admin resets two-factor sign-in; the person is told at sign-in and in Settings → Sign-in and security, admins in their notice. At most a few password hashes run at once (`HASH_PARALLEL`). Share-link and feed tokens: wrong ones per address, and every use per link or feed; a working one is no longer refused because of others' wrong ones. |
| 2.2.2 | Weak authenticators (SMS, email) limited | N/A | There are none. |
| 2.2.3 | Notify after authentication changes | N/A | Sanguity has no email, and its notifications (#1130, to the install's own server, opt-in) carry only new records and dose reminders. Changes are in the account activity log for admins (`2fa.on`, `password`, `passkey.add`, ...), and the person sees their own sessions and passkeys. |
| 2.3.1 | One-time passwords random and short-lived | **Fixed** | 4 groups of 4 from 31 lowercase letters and digits, 79 bits, easy to read aloud (`accounts.temp_password`, #1430), which must be replaced at first sign-in, and expire after `TEMP_PASSWORD_DAYS`. |
| 2.3.2 | Users can enrol their own authenticators | Met | Authenticator app (`/api/me/2fa/*`) and up to 20 passkeys (`passkeys.PER_ACCOUNT`). |
| 2.3.3 | Renewal of time-bound authenticators | N/A | None are time-bound. |
| 2.4.1 | Passwords stored with an approved slow hash | Met | Argon2id with argon2-cffi's parameters (RFC 9106 low-memory profile), rehashed when they change (`security.needs_rehash`). |
| 2.4.2 | Salt of at least 32 bits | Met | 128-bit random salt per hash (argon2-cffi). |
| 2.4.3 / 2.4.4 | PBKDF2 / bcrypt parameters | N/A | Argon2id is used. |
| 2.4.5 | Extra step with a secret salt (pepper) | Fixed (#74) | Passwords are stored as Argon2id of HMAC-SHA256(pepper, password) (`security.hash_password`). The pepper is 256 random bits, kept in the `meta` table encrypted with the data key (`atrest.load_pepper`), so a copied database can't be checked against guesses without the key file. |
| 2.5.1 | Activation and recovery secrets not sent in clear | Met | One-time passwords are shown once to the admin, never stored in clear and never sent anywhere. |
| 2.5.2 | No password hints or security questions | Met | None. |
| 2.5.3 | Recovery doesn't reveal the password | Met | An admin reset makes a new one-time password. |
| 2.5.4 | No shared or default accounts | Met | The first account is created in the browser with a one-time setup code from the log (about 60 bits, throttled), removed once the account exists (`main._setup_code`). The first-run guide (#199) starts after that, signed in. |
| 2.5.5 | Notify when a factor changes | N/A | No channel, as for 2.2.3. |
| 2.5.6 | Forgotten password recovery is secure | Met | Only an admin, or the command line, can reset. Every session and known browser of the account ends (`accounts.set_temp_password`). |
| 2.5.7 | Lost authenticator needs identity checks | Met | Recovery codes, or an admin's reset (`disable_2fa`), which removes the authenticator app and every passkey and signs the person out everywhere. |
| 2.6.1 | Lookup secrets single-use | Met | `recovery_codes.used_at`. Using one also signs out every other session. |
| 2.6.2 | Lookup secrets of 112 bits, or salted | Fixed (#74) | Recovery codes stay 8 characters, each stored with its own random 128-bit salt as HMAC-SHA256(pepper, salt + code) (`twofactor.recovery_hash`). |
| 2.6.3 | Lookup secrets not guessable | Met | `secrets.choice`, throttled per account. |
| 2.7.x | Out-of-band verifiers | N/A | None. |
| 2.8.1 | Time-based OTPs have a short life | Met | 30-second steps, plus or minus one step for clock drift (`twofactor.DRIFT`). |
| 2.8.2 | OTP secrets protected | Met | Encrypted at rest with AES-GCM (`users.totp_secret`, in `atrest.FIELDS`). |
| 2.8.3 | Approved algorithms | Met | HMAC-SHA-1 TOTP (RFC 6238), the standard for authenticator apps. |
| 2.8.4 | OTP used only once | Met; **Fixed (#1213)** for codes sent together | Steps at or before `totp_last_step` are refused, and a code's step is saved only over an earlier one in one statement, so the same code sent twice at once is taken once (`accounts.code_right`). |
| 2.8.5 | Reuse of an OTP is logged | **Fixed** | Logged as `login.fail` with reason `code already used`. |
| 2.8.6 | OTP devices can be revoked | Met | The person can turn it off (with their password), or an admin can (`disable_2fa`). |
| 2.9.1 | Crypto authenticator keys protected | Met | Passkeys keep the private key on the device. Only the public key is stored. |
| 2.9.2 | Challenge nonce at least 64 bits | Met | py_webauthn's 64-byte random challenge, single use, 5 minutes (`passkeys._Challenges`). |
| 2.9.3 | Approved algorithms | Met | py_webauthn's defaults (ES256, RS256, EdDSA), user verification required. |
| 2.10.1 | No shared secrets between services | Met | The app and nginx share no credential. The app and the watch receiver share each profile's upload secret, sealed with the data key (`watch_keys.publish`), and the key file. |
| 2.10.2 | No default credentials | Met | None. A profile has no upload secret until an owner or editor makes one. |
| 2.10.3 | Service secrets stored securely | Met | The data key is a mode-600 file outside the data, mounted read-only (`compose.yaml`). A connected source's client secret, tokens, refresh tokens and private keys are encrypted at rest (`smart_clients.secret`, `connections.secret`). |
| 2.10.4 | No secrets in source or config | Met | Keys, codes, tokens and upload secrets are generated at install or use time. `.env.example` holds none. |

## V3 Session management

| # | Requirement | Result | Why / where |
|---|---|---|---|
| 3.1.1 | Session token never in a URL | Met | Cookie only. Two-factor tickets, passkey states and share-link tokens go in request bodies; a share link's token is after the `#` of `share.html#…`, which browsers never send, and the page takes it out of its address once read, so a printed page's header or footer doesn't carry it (#1555). The browser's own history and address suggestions still hold the address first opened, token and all, which `history.replaceState` can't reach; #1555 is about print. The one token in an address is a calendar feed's, which isn't a session (13.1.3). |
| 3.2.1 | New token at sign-in | Met | `main._start_session` at every sign-in. |
| 3.2.2 | At least 64 bits of entropy | Met | 256 bits (`security.new_token`) for sessions, share links and calendar feeds; 256 bits (`secrets.token_urlsafe(32)`) for a profile's upload secret and a connected source's sign-in state. |
| 3.2.3 | Stored safely in the browser | Met | HttpOnly cookie. Only its SHA-256 is in the database; so are share-link and feed tokens (`share_links.token_hash`, `calendar_feeds.token_hash`) and the sign-in state (`connect_pending.state_hash`). The upload secrets must be compared with an uploaded signature, so they're kept sealed with the data key instead. |
| 3.2.4 | Approved random generator | Met | `secrets`. |
| 3.3.1 | Sign-out ends the session on the server | Met | `POST /api/logout` deletes the session row; a pending connected-source sign-in of that session goes with it (`connect_pending` cascades). |
| 3.3.2 | Re-authentication after 12 hours, or 30 minutes idle | **Changed** (#76; partly Accepted) | 12 hours from sign-in on an account without a second factor, 30 days with one (`main._lifetime`). The idle limit is off by default; with it on (and at a sign-in's own end), a page left open hides what it shows once the limit passes and goes to the sign-in page unless the server, asked within 10 s, says the sign-in is still in use; with something written and not saved, it stays out of sight and asks to sign in again in another tab, to save it (#1202, `pwa.js` SgIdle; the offline copy's view at its end, `offline.js`). |
| 3.3.3 | Option to end other sessions after a password change | Met; **Fixed (#1727)** | They end automatically (`change_password`), along with other known browsers and in-flight sign-in tickets (`accounts.sign_out_others`, #1566). No sign-in under way as that happens starts a session after it: each starts its session in one transaction that first confirms what it checked is still there, the account not disabled. `main.login`: the account's `pw_hash` is still the one the password was checked against; if not, the password is checked once more against the hash there now (another sign-in's rehash), else refused as a wrong password; its rehash of a pre-pepper hash replaces only that hash. `main.login_passkey`: the passkey is still registered. `routes_oidc.login_return`: the identity is still linked (`oidc.still_linked`). A second step (`main.login_code`, `main.login_passkey` with a ticket): the ticket keeps what its first step checked, a digest of the password's hash or the provider's identity, and `main._first_still` confirms it, else it's refused as a ticket gone stale. A password change, turning two-factor off, starting or confirming its setup, new recovery codes, removing a passkey, and unlinking a sign-in provider, by a session ended while it was checked (its password, a code or a fresh sign-in) (a change elsewhere, an admin's reset or disable), are refused with 401 (`main._session_holds`, in the change's transaction), as are adding a passkey and linking a sign-in provider by a session ended after the request read it (#1750); the change's UPDATE is only over the hash it checked, so it can't land over an admin's reset, and a pending authenticator secret can't be written back after a change cleared it. A session still signed in whose hash changed meanwhile (another device's rehash, the form sent twice) is never told 401 (#1224): its password is checked once more against the hash there now, and it goes on, or gets 403 (tests `test_api.py` `test_a_sign_in_checked_as_the_password_changes_starts_no_session`, `test_a_pre_pepper_rehash_doesnt_undo_a_password_change`, `test_a_passkey_sign_in_as_its_passkey_is_removed_starts_no_session`, `test_a_sign_in_checked_as_its_account_is_disabled_starts_no_session`, `test_a_second_step_whose_password_changed_starts_no_session`, `test_two_sign_ins_racing_a_rehash_both_start`, `test_a_password_change_over_an_admins_reset_mid_check_is_refused`, `test_two_factor_off_from_a_session_ended_mid_check_is_refused`, `test_an_account_disabled_during_its_code_step_starts_no_session`, `test_a_password_change_racing_a_rehash_goes_on`, `test_a_password_change_sent_twice_keeps_its_session`, `test_two_factor_start_from_a_session_ended_mid_check_is_refused`, `test_two_factor_confirm_from_an_account_disabled_mid_check_is_refused`, `test_removing_a_passkey_from_a_session_ended_mid_check_is_refused`, `test_adding_a_passkey_from_a_session_ended_mid_request_is_refused`, `test_new_recovery_codes_from_an_account_disabled_mid_check_are_refused`; `test_oidc.py` `test_an_oidc_sign_in_as_its_identity_is_unlinked_starts_no_session`, `test_a_link_from_a_session_ended_mid_return_is_refused`, `test_an_unlink_from_a_session_ended_mid_request_is_refused`). |
| 3.3.4 | Users can see and end their sessions | Met | `GET/DELETE /api/sessions`, `revoke-others`, and Settings → Sign-in and security. |
| 3.4.1 | Secure attribute | Met | Set over HTTPS (`main._secure`). The Secure cookie setting (Settings → Install → Accounts and sign-in → Sign-in rules) can force it Always or Never. |
| 3.4.2 | HttpOnly attribute | Met | Session and device cookies (test `test_cookie_flags`). |
| 3.4.3 | SameSite attribute | Met | `Strict`. A connected source's sign-in comes back through a page (`/connect/return`) that posts the code same-origin, since a strict cookie isn't sent on the vendor's redirect. |
| 3.4.4 | `__Host-` prefix | **Fixed** | Over HTTPS, as described above. |
| 3.4.5 | Path set narrowly | Met | The app owns the whole host. The device cookie is limited to `/api/login`. |
| 3.5.1 | OAuth: refresh tokens kept by the relying party | Met | A connected source (#32, #91) is OAuth 2 with PKCE (S256); its refresh token or private key stays on the server, encrypted, and is deleted on disconnect, after revoking it where the vendor allows. The sign-in's state is single use, bound to the session that started it, and lasts 10 minutes (`connections.finish`). |
| 3.5.2 | Static API keys avoided for users | Met | None for people. The phone's upload secret is a device credential for one profile's watch data only, replaced from the Sources page (Accepted A1 on how it travels). |
| 3.5.3 | Stateless tokens signed and checked | N/A | None are relied on: a vendor's access token's `aud` and `iss` are compared with what was asked, and the token itself goes back only to that vendor. SMART Health Cards' signatures are checked against their issuer's keys (`shl.check_card`). |
| 3.7.1 | Re-check before sensitive changes | Met; **Fixed (#590)** | Changing the password needs the current one. Turning 2FA on or off, adding a passkey and removing one need the password (turning it on and removing a passkey didn't, #590); removing a passkey also signs out every other session, and it and a password change end the account's calendar feeds (#597). Turning on the first second factor (the authenticator app or a passkey) signs out every other session too (`accounts.end_other_sign_ins`, #1568), so none made with the password alone outlasts the second factor. New recovery codes need a code. Deleting a profile needs its name typed and a fresh check (`main.delete_profile`). The most powerful admin actions need a fresh check (4.3.3). |

## V4 Access control

| # | Requirement | Result | Why / where |
|---|---|---|---|
| 4.1.1 | Enforced on a trusted service | Met | Every check is in the API. nginx serves no data (`nginx.conf`, last `location`); pages, the guide and Settings (its Install part too) hold none and ask the API. |
| 4.1.2 | Access-control data can't be changed by the client | Met | Roles come from `memberships` on the server. The admin flag is changed by admins only, never by yourself (`edit_user`). |
| 4.1.3 | Least privilege | Met; see A2, and A4 (fixed, #219) | Viewer, editor and owner per profile (`main.need`), as in [Who can reach what](#who-can-reach-what). Admin manages accounts and the install but sees no records. A setting's scope decides who changes it (`settings.may_change`). Every route is listed with its check (`tests/test_security_refresh.py`). |
| 4.1.5 | Fails securely | Met | Errors are raised before any data is read. A profile that isn't shared with you is a 404 (`need`). A refused share-link or feed token is the same bare 404 whatever the reason. |
| 4.2.1 | No insecure direct object references | Met | Every profile route calls `need()`. What's inside a profile (uploads, jobs, imports, edits, journal entries, cost marks, "same result" decisions, connections, share links, calendar feeds, documents) is looked up with its profile's id, so another profile's id finds nothing. Sessions and passkeys are matched to the caller's `user_id`; a feed only by its owner, or by an owner of its profile. A sign-in coming back from a vendor is checked against the profile and session it was started from. |
| 4.2.2 | CSRF protection | Met | `X-Sanguity` header plus Origin check on every state-changing `/api/` call (`main.guard`), and SameSite=Strict (`test_csrf`). |
| 4.3.1 | Admin interfaces use multi-factor | Met (#75) | The `admin` dependency refuses every admin route, Settings → Install's backups, vendor setup, lab-name matches and install settings included, until the admin has an authenticator app or a passkey, once the server has more than one account. |
| 4.3.2 | No directory browsing or metadata files | Met | nginx serves an allow-list of paths, with no autoindex. |
| 4.3.3 | Step-up for lower-value systems | Met (#75); **Fixed (#590, #1564)** | Resetting a password, turning off someone's two-factor sign-in, making or removing an admin, disabling an admin, enabling a disabled account, removing any account (#1564), turning scheduled backups off or keeping fewer (#200), deleting what a restore replaced (#595), every change to a server setting (#1006: the install's settings, Sync defaults among them, and requiring two-factor sign-in for everyone, each logged with its old and new value), and every way an admin could reach a profile's records (#590: disabling its only owner, giving a profile without an owner a new one, removing an account while handing its profiles over), and deleting a profile, the demo profile among them (#1208), and setting up or changing off-site copies, a recovery phrase, bringing a copy back, deleting copies and turning off-site copies off (#156) (`main.fresh`) need the password, a code or a passkey within `REAUTH_MINUTES` (5); a sign-in with the provider counts only by its ID token's `auth_time` (#1187). A passkey must verify the person for it (#930: a PIN or a biometric, asked for and checked, with a challenge issued for the fresh check only), as it does when it signs in without the password. |

## V5 Validation, sanitization and encoding

| # | Requirement | Result | Why / where |
|---|---|---|---|
| 5.1.1 | HTTP parameter pollution | Met | FastAPI and pydantic take one typed value per parameter. |
| 5.1.2 | Mass assignment | Met | Each route has its own pydantic model with only the fields it accepts; the one route taking a free object (`PATCH .../connections/{id}`) refuses any key but `kinds`, `since` and `attach`. |
| 5.1.3 | Input validated by allow-list | Met | Roles, schedules, feed details and similar are `Literal`s; settings each have a checker (`settings.define`); share-link sections, dates and labs are checked (`share_links.clean`); upload paths are normalised and refused if absolute or with `..` (`uploads.clean_path`); time zones match a pattern. nginx caps request bodies (see [Deployment defaults](#deployment-defaults)). |
| 5.1.4 | Structured data typed | Met | pydantic. |
| 5.1.5 | Redirects only to allowed places | Met | No redirect takes a URL parameter, and the old addresses (`account.html`, `admin.html`, `import.html`: `www/js/moved.js`) send the browser only to a page of their own tables, reading the `#` as an id, never as an address (#1188; `tests/test_security_refresh.py` Moved). A connected source's sign-in redirects to the vendor's authorization address from the discovery an admin tested, and back to the Sources page. Signing in goes back to the page this tab was signed out on, kept by that page in the tab's own storage, only when it's a page of the app by its name (no host, scheme, folder or backslash; not the sign-in, setup or a share link's page), else the records page, as it is for another account than the one this tab's pages last had; a sign-in that ended or was ended clears it (#1501, `login.js` askedPage). |
| 5.2.1–5.2.3 | Rich text, unstructured input, SMTP | N/A | Journal entries, questions and notes are plain text, shown with `textContent`. No email. |
| 5.2.4 | No eval of user data | Met | None in the server or the pages; the CSP forbids inline script and eval. Milestone rules are regular expressions, length-limited and checked for catastrophic backtracking (`tests/test_milestones.py`), and run only on the server, within a time limit; the page never runs one (#1468). |
| 5.2.5 | Template injection | N/A | No server-side templates. The PDF is drawn by `pdfdoc.py` from text. |
| 5.2.6 | SSRF | Met (was N/A); see A9 | The server's only way out is `server/net.py`, with a permit per purpose naming the hosts allowed (`outside.py`): a connected source's hosts as an admin set it up and tested it, or a Health Link's host after an editor confirmed it. Any other host is refused, and a disconnected source's hosts at once, even mid-pull. Health Links: HTTPS only, public addresses only, the checked address connected to, same-host redirects only. `tests/test_outside.py` checks that nothing in `server/` opens a connection any other way. Off-site copies (#156): only the storage host an admin set, read before each request (`offsite_jobs.hosts`, `server/offsite_jobs.py:187-210`); `http://` only when every address of the name is local, connected to the checked address (`server/offsite_s3.py:433-451`, `:478`). |
| 5.2.7 | SVG scriptable content | Met | Uploaded SVG isn't served (not in `DOC_TYPES` or `PART_TYPES`). |
| 5.2.8 | Template languages | N/A | None. |
| 5.3.1 | Output encoded for its context | Met | The pages build the DOM with `textContent` and attributes (`el()` in `www/js/util.js`); no `innerHTML` in `www/js`. The calendar feed escapes and folds each value (RFC 5545, `calendar.escape`). The PDF writes text, not markup. |
| 5.3.3 | Protection against reflected, stored and DOM XSS | Met; A8 fixed (#221) | As 5.3.1. Records are shown as text. Documents run under `script-src 'none'` (`main.DOC_CSP`), and an HTML record is sandboxed, in the app's panel and in a tab of its own (`main.HTML_SANDBOX`). A provider's logo is shown only if it's a `data:` image. On an HTTPS install, an HTML record's pictures can't log an export in the name of whoever opens it: Export everything and the tax-year report, the GETs that log one, refuse a request the browser says is for anything but a page or a fetch (`Sec-Fetch-Dest`; `main.page_or_fetch`, #1484). Over plain HTTP, see A11. |
| 5.3.4 | Parameterized database queries | Met | Every value is a `?` parameter. The f-strings in SQL hold fixed table and column names only. |
| 5.3.6–5.3.7, 5.3.10 | JSON, LDAP and XPath injection | N/A | None. |
| 5.3.8 | OS command injection | Met | No shell, ever: the programs the app runs are its own Python readers in a child process (`python -I -B`: `server/sandbox.py`, `importers/pdf_labs.py`, `ocr.py`'s PDF reader, `directory/build.py`), Tesseract for text recognition, and the demo's generator, each with an argument list fixed in the code; a language's name is a code matched to `[a-z_]{3,16}` before it's a file's name (`ocr.LANG_FILE`). Text recognition's picture goes on Tesseract's standard input (#1129). |
| 5.3.9 | Local file inclusion | Met | Document paths are fixed at import and checked to be inside the profile's or exports folder (`profiles.resolve_document`, `_inside` with `realpath`). A backup is named, never given as a path (`backup.NAME`). |
| 5.5.1–5.5.3 | Deserialization | Met | JSON only; no pickle or YAML. JSON from outside (a request's body, a passkey's client data, a health link's files and cards, a sign-in provider's tokens and answers, a FHIR server's, an uploaded file, an export loaded back) nested past 100 levels is refused in words before it's parsed (`server/nesting.py`; a phone's upload past 64, `watch/receiver.py`); JSON inside a passkey's attestation, which the WebAuthn library reads, is refused as it's read (`passkeys.register`); and every thread has 4 MiB of stack, the updater's too (`server/__init__.py`, `docker/updater.py`; `tests/test_nesting.py`, `tests/test_updater_container.py`). XML importers refuse a document that declares a `DOCTYPE` or `ENTITY` before reading it into a tree (C-CDA, CareSpace: expat itself reads the prolog, in whatever encoding it will read the document in, UTF-16 without a byte-order mark included) and OFX 2.x bank statements (first refused past 100,000 `=`, a bound on the attributes expat builds whole for one element, then the same check, `common.refuse_xml_decls`, then a parser target that builds no tree), or any `<!ENTITY` (Apple Health, whose own DOCTYPE only declares elements); Python's expat doesn't load external entities, and the image's is current (Alpine's, with its protection against entity expansion). OFX 1.x (SGML) is read by the importer's own linear tokenizer, with no DTD and no entities but OFX's five named ones and numeric references, each text capped at 4,096 characters. A backup's tar is checked member by member, regular files with safe names only, against its manifest, before anything is read (`backup.verify`). An S3 storage's answers (#156) are read with expat refusing a `DOCTYPE` or `ENTITY`, at most 1 MiB, and only their fields are kept (`offsite_s3._xml`, `server/offsite_s3.py:207-239`, `:118`, `:242-251`). |

## V6 Stored cryptography

| # | Requirement | Result | Why / where |
|---|---|---|---|
| 6.1.1–6.1.2 | Private and health data encrypted at rest | Met; see A3 | AES-256-GCM for every file Sanguity writes and every sensitive database field (`crypto.py`, `atrest.FIELDS`). Since Phase 1 that includes uploads and their file names, previews, import names, corrections, typed-in records, settings, the journal, cost marks, "same result" decisions, share links' names and scope, visit prep (#1668), outside contacts' hosts, a connection's tokens, patient id, errors and attachments, and each profile's upload secret. `tests/test_security_refresh.py` fails on any new text column that is neither encrypted nor listed as plain with why. Plain on purpose: usernames and profile names, ids, hashes, states and times, install configuration (connected-source apps, backup runs), your own original exports (read-only) and downloads from "Export everything". Off-site copies (#156) are sealed again under a key derived from the data key (HKDF, `offsite.outer_key`, `server/offsite.py:104-107`) before they leave, and the key envelope under the recovery phrase's scrypt key (`server/offsite.py:392`, `:407`). |
| 6.1.3 | Financial data encrypted | Met | Claims, payments and cost marks are encrypted with the records. |
| 6.2.1 | Fails securely | Met | A failed GCM tag check raises an error, and nothing is returned. Start-up stops with a reason if the key is missing or wrong (`atrest.check_key`). |
| 6.2.2 | Proven primitives | Met | AES-GCM, HKDF and scrypt from `cryptography` (OpenSSL); Python's `secrets`, `hashlib` and `hmac` (and HMAC-SHA256 for S3's SigV4, `server/offsite_s3.py:83-95`). |
| 6.2.3 | Safe modes, IVs and padding | Met | GCM with a random 96-bit nonce for each encryption, and a 128-bit tag. |
| 6.2.4 | Algorithms can be replaced | Met | Formats carry a version marker (`SGE1`, `enc:1:`) and a key id. Keys rotate with `setup new-key` and re-encryption at start-up. An off-site copy's header names its outer key's id, so after a rotation the right data key is found (#156; `server/offsite.py:171`, `:225`). |
| 6.2.5 | No weak algorithms | Met | SHA-1 only inside HMAC for TOTP, as RFC 6238 specifies. MD5 only as S3's `Content-MD5` transfer check, which object lock requires, never for security (`hashlib.md5(usedforsecurity=False)`, #156; `server/offsite_s3.py:286`, `:569`). |
| 6.2.6 | Nonces unique | Met | 96 random bits each time. |
| 6.2.7 | Encrypted data authenticated | Met | GCM. |
| 6.2.8 | Constant-time comparisons | Met | `hmac.compare_digest` for the setup code, TOTP and the receiver's signatures and secrets (every profile's compared, so the time doesn't say which matched). Tokens are looked up by their hash. |
| 6.3.1 | Approved random generator | Met | `secrets` everywhere. |
| 6.3.2 | Random GUIDs | N/A | None. A calendar event's UID is a keyed hash that says nothing (`calendar._uid`). |
| 6.4.1 | Key management | Met | Key file outside the data and the backups, mode 600, rotation documented (`crypto.py`, README). Settings → Backups shows where it is, as a reminder to keep a copy elsewhere. Older data keys an off-site copy still needs are kept sealed in meta `offsite.keys` (#156; `server/offsite.py:516`, `:703-745`), and in the key envelope at the storage under the recovery phrase (`server/offsite_jobs.py:821-967`). On a new machine, `docker/setup.py recover-offsite` writes the key file back from the envelope (`server/offsite_recover.py`). |
| 6.4.2 | Key kept in an isolated module | Accepted | The key is a file held in the app's memory. The README shows how to keep it in a Docker/Podman secret or a systemd credential instead. |

## V7 Errors and logging

| # | Requirement | Result | Why / where |
|---|---|---|---|
| 7.1.1 | No credentials or session tokens in logs | Met; **Fixed (#203)** for nginx | uvicorn's access log is off, and since #203 so is nginx's, whose lines held a connected source's sign-in code. The security log leaves out passwords, codes, tokens and usernames that match no account (`test_security_log`). Share-link and feed tokens, upload secrets, Health Link keys and passcodes, and a source's tokens are never logged; outside contacts are logged by host only. The off-site thread logs no sign-in, phrase, key, path at the storage or anything the storage said (`server/offsite_jobs.py:613-639`; `tests/test_offsite_jobs.py` `test_no_secret_phrase_key_or_storage_words_anywhere`). |
| 7.1.2 | No other sensitive data in logs | **Fixed (#203)** | Before: nginx logged uploaded file names, provider searches and documents' file names, and a failed import or pull logged its exception's message, which can name a file or quote a record. Now: no access log, and exceptions are logged by type and place only (`main.QuietTracebacks`; the watch receiver's by type and line, `receiver.quiet`, #592). Start-up and build messages name profiles by number. The diagnostic report's recent errors (#1118) are kept in memory only, the last 20, each its class, route template or thread and `server/` frames, never a message or a line of code. The off-site thread logs no sign-in, phrase, key, path at the storage or anything the storage said (`server/offsite_jobs.py:613-639`; `tests/test_offsite_jobs.py` `test_no_secret_phrase_key_or_storage_words_anywhere`). |
| 7.1.3 | Security events logged | **Fixed** | `main._audit` (see [Fixes made](#fixes-made)). Since Phase 1 also `share.refused`. |
| 7.1.4 | Enough detail to investigate | **Fixed** | Each line has the time, event, address, account and reason. |
| 7.2.1 | Authentication decisions logged | **Fixed** | `login.ok` (with method), `login.fail` (with step and reason), `login.throttled`, `setup.fail` and `reauth.fail`. |
| 7.2.2 | Access-control failures logged | **Fixed** | `access.denied` (profile, role needed) and `csrf.refused`. |
| 7.3.1 | Log injection prevented | Met | Each event is one JSON-encoded line. Activity details are stored as JSON and shown with `textContent`. |
| 7.3.3 | Logs protected | Met | Docker's own log storage on the host. A profile's activity log is readable only by its owners, and is in Export everything only when an owner exports (#589); such an export uploaded on an import page is kept without it, as an upload is in every editor's Export everything (#918, `export.strip_uploads`), and its visit prep's
`prep/only-me.json` is never written into anyone's Export everything, read back for its uploader alone as it's saved and
then taken out (visit-prep 8, `jobs._prep_own`); account events, backups, vendor setup and outside contacts with no profile, by admins. |
| 7.3.4 | Time synced | N/A | The host's clock. |
| 7.4.1 | Generic error message | Met | Unhandled errors return a plain "Internal Server Error". Debug mode and tracebacks are never sent. A failed import tells the person why in plain words, stored encrypted. |
| 7.4.2 | Exception handling | Met | Known failures map to clear 4xx answers. A failed import saves nothing (`tests/test_jobs.py`); a failed pull backs off and says so; a failed backup is shown in Settings → Backups. |
| 7.4.3 | Last-resort handler | Met | Starlette's, logged quietly (7.1.2). |

What is in each profile's activity log, readable by its owners: views and document opens (once per session), every
change (uploads, imports and their undo, corrections, typed-in records, journal entries, cost marks, settings,
names), exports, visit summary PDFs made (sections and dates, never the questions or a result), sharing changes,
share links made, revoked and every view of one (by "share link", with the viewer's address, never the token),
calendar feeds made, rotated, changed and revoked (fetches only as "last fetched"), the upload secret made or
replaced, connected sources connected, changed, disconnected and stopping, and each outside contact. Account events,
readable by admins: account changes, require-two-factor, lab-name matches, install settings, vendor setup, backups
made, failed, checked and the schedule changed, and diagnostic reports made (only whether recent errors were asked, never what a report said, #1118).

## V8 Data protection

| # | Requirement | Result | Why / where |
|---|---|---|---|
| 8.1.1 | Sensitive data kept out of caches | Met | `Cache-Control: no-store` on pages and every API answer (checked for each route in `Reach.test_the_access_table`), PDFs and exports included. A calendar feed is `private, max-age=0`: the calendar app may keep it, never a shared cache. The service worker never handles `/api/` (`www/sw.js`). |
| 8.1.2 | Cached copies on the server purged | N/A | No server cache. An upload's decrypted copy for an import is in a private temporary folder removed when the import step ends (`uploads.open_plain`); the PDF is made in memory. |
| 8.1.3 | Few parameters, no sensitive ones in URLs | Met; see 13.1.3 | Sensitive values go in request bodies. An upload's file name is a query parameter (the body is the file), no longer logged by nginx (#203). |
| 8.1.4 | Abnormal request volume detected | Fixed (#78); **Fixed (#931)** | Failed sign-ins are throttled, logged and kept 30 days (`alerts.py`); admins see a notice over Settings → Install. So are a signed-in session's wrong passwords and codes (the fresh check, a password change, two-factor sign-in turned on or off, a passkey added or removed: #931), throttled per account as sign-in is (`security.password_keys`), and counted apart in the notice. Share links and feeds are throttled per link or feed. Other endpoints need a signed-in session and aren't rate-limited (Accepted). |
| 8.1.5 | Backups made | Met | `server.manage backup`, or **Settings → Backups** (Back up now, or a daily or weekly schedule, #200): a consistent SQLite copy plus files, with a manifest of SHA-256 hashes and row counts, and the watch receiver's databases (each a whole snapshot it replaces at once) and archived uploads (#227), counted too. The database is snapshotted before the files are read, and again if a file is removed while they're read, so a backup holds every file its database names (#592). **Check a backup** restores one into a temporary folder in the backups folder, compares it (each table's rows, and every journal photo, uploaded file and document a row names) and deletes it, leaving the live data as it was. Each backup's manifest is sealed with the encryption key, so Check and a restore notice when it isn't as it was made: a missing seal is a note for a backup of 0.3.7 or earlier (a restore asks for a typed yes) and not good for one a later version made (a restore says so before it asks, and the update's way back takes no such backup), and a restore compares each file it takes out with the checksums it checked. Admins only (with their second factor); turning the schedule off or keeping fewer needs the fresh check (4.3.3); no endpoint downloads or restores a backup. Off-site copies (#156): each verified backup sealed again and sent to S3-compatible storage an admin sets up, listed each day and checked monthly by restoring a copy into a temporary folder (`server/offsite_jobs.py:530-576`, `:1491-1511`). |
| 8.1.6 | Backups stored securely | Met | The data in them is encrypted, and the key isn't included. Off-site copies are sealed again before they leave (`server/offsite.py:104-107`), and SigV4 never sends the secret key (`server/offsite_s3.py:95-113`). |
| 8.2.1 | Anti-caching headers | Met | As 8.1.1. |
| 8.2.2 | Nothing sensitive in browser storage | Met; see A5, and A6 (fixed, #220) | `localStorage` holds view preferences only: theme, period, tab, which lab series are picked or shown as a table (until sign-out, #220), the profile last opened, and a random mark, another at each sign-in, which says nothing of whose. `sessionStorage` holds an entry's id across a reload. The one copy of records a device may keep is offline records (#56), off unless turned on per device. |
| 8.2.3 | Browser data cleared at sign-out | Met; see A5 | Session cookies are deleted; the offline copy is deleted at sign-out, on reaching the sign-in page, on a 401 and at the sign-in's end. A sign-out made without the server (offline) deletes the copy at once and ends the session once the server is reached; until then every page opens on the sign-in page, which says so (#422), and every tab already open goes there at once (a storage event), so none keeps the session alive; what the sign-in left waiting (a theme picked offline for the account) is deleted with the copy, so it never reaches the next account signed in on the device (#429), and so is the account's theme as the browser keeps it for the first frame (#433). Log out asks every open tab first (a BroadcastChannel question each answers from its own "Leave site?" guards), names those with changes not saved, and once it goes ahead sends them all to the sign-in page, online or not (#432). A sign-in tells the other tabs too (and one asleep, by the mark, as it's shown again): each hides what it shows and asks the server whose it is before it shows or saves anything more; its own person goes on where they were, for anyone else it's cleared and left, and with no answer it stays hidden and says so (`pwa.js` SgIdle, `login.js`). |
| 8.3.1 | Sensitive data in bodies or headers, not URLs | Met | As 8.1.3. |
| 8.3.2 | Users can export and delete their data | Met | Export everything (owners and editors), delete a profile (owners), remove an account (admins), leave a profile. Deleting a profile removes its uploads, documents, journal, share links, calendar feeds, connections and upload secret, and the watch receiver deletes what it kept for the profile (#588); no id of a deleted row is given to another (schema version 39). |
| 8.3.3 | Clear language on what's collected | N/A | Self-hosted: the install's owner holds the data. The README says what's stored and where; the Sharing page says plainly what each share-link section and calendar feed setting shows. The diagnostic report (#1118) says at its top what it holds and doesn't, and is shown whole before it's downloaded or copied. |
| 8.3.4 | Sensitive data identified | Met | `atrest.FIELDS` and the plain list in `tests/test_security_refresh.py`, `crypto.py`, `activity.py`, `backup.py`, and [database.md](database.md#what-is-encrypted). |
| 8.3.5 | Access to sensitive data audited | Met | Views and document opens are logged once per session per profile (a session's id is never another's, and the account must match too, #588), share-link views every time, PDFs and exports each time, readable by owners (`activity.once`, `activity.log`). |
| 8.3.6 | Sensitive data cleared from memory | N/A | Python offers no reliable way. |
| 8.3.7 | Sensitive data encrypted | Met | As V6. |
| 8.3.8 | Retention | Met | The activity log keeps 365 days (`ACTIVITY_DAYS`); an ended share link stays listed for its owners 30 days, and is deleted when a link is next made. An upload (a sealed copy of the files sent) is kept while it waits in review or an import holds it, until that import is undone or the profile deleted; one cancelled, failed, interrupted or saving nothing new goes with it (`jobs.py`, #547), and its job keeps only how many records it held (one that failed, in the phone app, its files' name too), never the samples, lab names or matches its review showed (#591, `jobs.counts_only`), and any left over (still being sent after a day, or read by a job and now held by no job, import or document) at the next start (`uploads.cleanup`). The watch receiver keeps a profile's phone data while a profile reads its slot or a secret uploads to it: a deleted profile's goes when it's deleted (#588), a slot nothing names (left by a profile deleted before that) a week after the receiver first finds it so (`SLOT_GRACE_DAYS`), and what a restore replaced (`before-restore-<time>/`) 30 days after (`RESTORE_KEEP_DAYS`, #593). So does the app: what a restore replaced (`DATA_DIR/before-restore-<time>/`, which may hold a profile deleted before the restore or since) is deleted `RESTORE_KEEP_DAYS` (30) after the restore, at start and hourly while the app runs, or at once by an admin's **Delete now** on Settings → Backups, each deletion an account event; no backup includes it, as a backup takes only the database, `profiles/` and `build/` (#595, `backup.sweep_replaced`). Records are kept until their owner deletes them. A payments file (#1164) goes once its import is saved, keeping only the payments chosen, and one left waiting in review goes after 7 days; one imported with 0.3.7, which kept the file, stays until that import is undone or the profile deleted. Off-site copies: the newest of each of the last 7 days, 4 weeks and 12 months, unless the storage's own rule deletes them (`server/offsite.py:748`, `server/offsite_jobs.py:1200-1267`). |

## V9 Communications

| # | Requirement | Result | Why / where |
|---|---|---|---|
| 9.1.1 | TLS for all client connectivity | Accepted; see A1 | HTTPS is the owner's reverse proxy or Tailscale, or the app's own built-in HTTPS listener (#1159, opt-in, on its own port), and passkeys, offline records and installing the app need it. The sign-in and Settings pages warn when opened over plain HTTP from outside the home network or a tailnet (`plainHttpWarning` in `www/js/util.js`). |
| 9.1.2–9.1.3 | Strong TLS settings | Accepted | Behind a proxy or Tailscale, the proxy's. The app's own built-in HTTPS listener (#1159, opt-in) uses the Python runtime's default TLS settings. |
| 9.2.1 | Outbound connections use trusted TLS | Met (was Accepted) | Connected sources and Health Links are HTTPS with the certificate checked against the system's trust store for the host; Health Links require TLS 1.2 or later. `http://` only with `CONNECT_ALLOW_HTTP`, for a local test server. nginx to the app stays on the compose network (Accepted). Off-site copies to S3 are HTTPS with the certificate checked (`server/net.py:462-463`); `http://` only to a local address (MinIO on the LAN), as notifications (`server/offsite_s3.py:433-451`). |
| 9.2.2 | Encrypted connections to other services | Met; nginx to the app Accepted | As 9.2.1. |

## V11 Business logic

| # | Requirement | Result | Why / where |
|---|---|---|---|
| 11.1.2 | Business limits | Met | At most 20 working share links per profile, 90 days each; one calendar feed per person and profile; one backup or check at a time; uploads, Health Links and pulls have size and count caps (`config.UPLOAD_*`, `SHL_*`, `SYNC_*`). One off-site run at a time (`server/offsite_jobs.py:367-382`); a copy at most 10,000 parts of 16 MB (`server/offsite_s3.py:128`); a listing at most 100,000 objects (`:120`, `:786-795`); an optional upload speed limit (`:361`). |
| 11.1.4 | Anti-automation | Met; **Fixed (#203)**; A10 fixed (#222) | As 2.2.1 for sign-in, share links and feeds; a pull backs off after failures and when the vendor says to wait; the watch receiver makes an address wait after 10 bad signatures (#222). |

## V12 Files and resources

| # | Requirement | Result | Why / where |
|---|---|---|---|
| 12.1.1 | Large files refused | Met (was: no uploads) | One file at most `UPLOAD_MAX_FILE_MB` (4 GB), an upload at most `UPLOAD_MAX_TOTAL_MB` (16 GB) and `UPLOAD_MAX_FILES` (20,000), counted as it's written and refused before any of it is read when the size is announced (`uploads.add_file`, `tests/test_uploads.py`). Health Links: `SHL_MAX_MB` and `SHL_MAX_FILES`. A connected source's attachments: `SYNC_MAX_ATTACHMENT_MB` and a budget per connection. |
| 12.1.2 | Compressed files checked | **Fixed** | A zip uploaded is unpacked on the server with symbolic links, absolute or `..` names and encrypted entries refused, the file and byte limits counted after unpacking, and any entry that unpacks to more than `UPLOAD_MAX_ZIP_RATIO` times its size refused as a zip bomb, counting what is written rather than what its header says (`uploads._unzip`). An ECG recording's samples are unpacked to at most `ecg.MAX_UNPACKED` (60 MB; a real one is under 200 KB). A zip inside an upload (MyChart's `visit-records/*.zip`) is held to the same rule as it is read (`common.read_member`, #1186), with its own count and size caps (`epic_mychart._cda_files`, a visit record at most 16 MB), and its documents are parsed one at a time. Because a member's deflate can be padded to pass the rule, what is parsed is bounded too: a C-CDA tree by an estimate of its memory as it is built, its elements, attributes and each piece of text (`ccda.MAX_TREE`, 320 MB, CareSpace's CCD included; a visit record's health system from its header's first `ccda.HEADER_ELEMENTS`, within `ccda.HEADER_TREE`), and every JSON file an importer reads whole by an estimate of its objects and text before it is read (`common.load_json`, `common.JSON_MEMORY`, 512 MB, across an upload's files for FHIR and MyChart). These are estimates, within a few percent of what was measured on the shapes tried, so what one file takes is near those figures rather than strictly under them. What is read before that child runs is bounded too: a zip is opened only when its entries use the packings ordinary zips use (stored, deflated, bzip2; any other, LZMA above all, is refused in words), and only when its own list of files, which its last bytes give, is at most `uploads.MAX_ZIP_LISTING` (32 MB) and `uploads.MAX_ZIP_ENTRIES` (200,000) long, which is measured before the list is read; a picture sent for a journal, document or card is taken apart in at most `journal_photos.MAX_BLOCKS` (100,000, and one more for each KB of the picture) blocks, a JPEG's segments or a PNG's or WebP's chunks (a progressive JPEG has tens, a 200 MB PNG written in 8 KB chunks about 25,000). And whatever a file's format, it is read in a child process (`server/sandbox.py`, #1186): every upload's detect, parse and check, a connected source's pull, an uploaded Apple Health export's rewrite without what isn't kept (`uploads.rewrite`), and Export everything's copy of one without its cycle records (`uploads.handed_on`, cut where the child is refused; its time limit 10 minutes and a second for each `uploads.HANDING_RATE`, 100 KB, of the file, as it runs while the download is read; at most one rewrite child and one hand-out child per account, on locks of their own, `account_rewrites` and `account_handouts`), run in a new interpreter (`python -I -B`) with an address-space limit of 1.5 GB (`RLIMIT_AS`) and 10 minutes, sending back plain values only (a restricted unpickler), so a file that needs more is refused in plain words and the server's own process never parses what was sent. `server.manage import` has its own limits (Phase 1). What the child holds, and what it doesn't: it limits time and memory, keeps a file from being read in the server's own process, and gets only a short list of the server's environment (`sandbox.KEEP_ENV`, the `SANGUITY_` paths of `config.CONTAINER`, the language and time zone; none of the secrets, tokens or proxy settings a compose file or `.env` gives the server). It runs as the server's user, so it can still open the files that user can (the key file among them: some jobs read sealed files) and can still reach the network; it is not a boundary between the file's reader and the rest of the server's user's reach (`tests/test_importers.py` `ChildEnvironment`). |
| 12.1.3 | Per-user quota | Accepted | Limits are per upload; an editor can make more uploads. A household's own server, whose editors are trusted with the records; abandoned uploads are removed after a day, and an upload whose import failed, was cancelled or kept nothing is removed with it (#547). |
| 12.2.1 | File type checked | Met | Importers recognise files by their content, and an upload that no importer reads saves nothing. Documents are served from a fixed table of types; anything else downloads as `application/octet-stream`. |
| 12.3.1 | Submitted file names not used directly | Met (was: no uploads) | Uploaded files are stored under random names; the name sent is kept encrypted and normalised by `uploads.clean_path`. Documents are reached by random id. |
| 12.3.2 | No path traversal | Met | `uploads.clean_path` (no absolute paths, `..`, drive letters, backslashes or control characters), the decrypted copy checked to be inside its folder (`uploads.open_plain`), and `_inside` with `realpath` for documents (tests: `test_document_paths`, `tests/test_uploads.py`). A document's download name (`?download=1`, #1227) is made on the server from its record's day and title, never from the request: letters, digits, spaces and `.,()&'-` only, no leading dot, at most 120 characters, then the stored extension (`documents.file_name`; `tests/test_documents.py` `test_hostile_titles_make_a_safe_header`). |
| 12.3.3 | No remote file inclusion | Met | Nothing fetched is ever run or included; what a source or Health Link returns is parsed as data. |
| 12.3.4 | No reflected file download | Met | `Content-Disposition` carries the quoted original name. API answers are `attachment` (14.4.2). |
| 12.3.5–12.3.6 | OS commands and file paths | Met | As 5.3.8: no shell, and no file path from a request reaches a program. |
| 12.4.1 | Files stored outside the web root | Met | nginx serves only `www/`. Records, uploads and backups are reached through the API, or not at all. |
| 12.4.2 | Antivirus scan | Accepted | Uploads are your own exports, stored encrypted, parsed as data and never run; documents are served under `script-src 'none'` with `nosniff`. A virus scanner is unusual on a home server; your devices' own protection applies when a document is downloaded. |
| 12.5.1 | Only allowed file types served | Met | nginx allow-list. The API's `DOC_TYPES` and `PART_TYPES`. |
| 12.5.2 | Uploaded files never run | Met | Documents are served under `script-src 'none'`, with `nosniff`. |
| 12.6.1 | SSRF allow-list | Met (was N/A); see A9 | `net.Permit` (5.2.6). The hosts a connected source may contact are those of the discovery an admin tested; an admin can point a source at a local FHIR test server, nobody else can add one. Off-site copies (#156): only the storage host an admin set, read before each request (`offsite_jobs.hosts`, `server/offsite_jobs.py:187-210`); `http://` only when every address of the name is local, connected to the checked address (`server/offsite_s3.py:433-451`, `:478`). |

## V13 API and web service

| # | Requirement | Result | Why / where |
|---|---|---|---|
| 13.1.1 | Same encoding throughout | Met | JSON over UTF-8; iCalendar and PDF for the two downloads that are those. |
| 13.1.3 | No sensitive data in API URLs | Met; calendar feeds Accepted | Ids, a search and an upload's file name only, none of them logged (#203). A calendar feed's token is in its address because a calendar app can't sign in: it opens only that person's feed of that profile, minimal by default, is stored as a hash, can be rotated or revoked at once, is deleted when the person loses access (so it can't answer again once they're back, #590) and on Sign out all other devices, an admin's reset and a recovery-code sign-in, and on changing one's own password or removing a passkey (#597, the owner's decision: the page says beforehand how many it ends), and is never logged by nginx or the app. |
| 13.1.4 | Authorization at both route and resource level | Met | Dependencies (`user`, `admin`), then `need()` per profile, then the profile's id on every lookup inside it. |
| 13.1.5 | Unexpected content types refused | Met | FastAPI accepts only JSON bodies for its models. An upload's body is the raw file, read only by the upload route. |
| 13.2.1 | Only intended HTTP methods | Met | Others get 405; nginx passes only POST to the share-link view and GET/HEAD to the feed. |
| 13.2.2 | JSON schema validation | Met | pydantic models. |
| 13.2.3 | CSRF protection | Met | As 4.2.2. |
| 13.2.5 | Content type checked | Met | As 13.1.5. |
| 13.2.6 | Message integrity | Met | The receiver checks each Health Connect upload's HMAC-SHA256 signature (A1 for Health Auto Export); Health Cards' signatures are checked. |
| 13.3.x, 13.4.x | SOAP, GraphQL | N/A | None. |

## V14 Configuration

| # | Requirement | Result | Why / where |
|---|---|---|---|
| 14.1.1 | Repeatable builds | Met | Dockerfile, hash-pinned requirements, CI builds and runs the stack (`.github/workflows/check.yml`). |
| 14.1.3 | Hardened server configuration | Met | Unprivileged users, read-only filesystems, no published app port, `server_tokens off`, no access log. |
| 14.1.4 | Redeploy is automated | Met | `docker compose up -d --build`. |
| 14.2.1 | Components up to date | Met | Dependabot: weekly proposals for the Python locks, the images and the GitHub Actions. The README's update command pulls newer images and base images (#77). |
| 14.2.2 | Unneeded features off | Met | No API docs or OpenAPI. Static serving only in development (`SANGUITY_SERVE_STATIC`). Outside contact only for what someone connected. |
| 14.2.3 | Subresource integrity for outside assets | N/A | Nothing is loaded from elsewhere (`default-src 'self'`): no fonts, maps or logos from other sites. |
| 14.2.4 | Components from trusted sources | Met | PyPI with `--require-hashes`. Official Python and nginx images. The provider directory is a bundled file, plus each install's own copy of Epic's and Oracle Health's published lists, which the server downloads only when an admin presses Add the lists or turned on the weekly update (#992), through the gateway from those two hosts alone, and reads in a process of its own. Release images carry GitHub build attestations, and each release's notes name both images' digests (#1598). The optional one-click updater installs only the images whose digests the release's notes list: the runner pulls by digest and checks each image's version label and its update rules before anything changes (#1598). |
| 14.2.5 | Inventory of components | Met | `requirements.txt` (with hashes) and the image tags. |
| 14.2.6 | Third-party components isolated | Met | Separate containers. The app has no published port and only nginx can reach it. The optional updater, the only container given the Docker socket, has no network and no ports (#1598). |
| 14.3.1 | Generic server errors | Met | As 7.4.1. |
| 14.3.2 | Debug modes off | Met | Nothing enables them. |
| 14.3.3 | No version headers | Met | `server_tokens off`. uvicorn `server_header=False`. |
| 14.4.1 | Content-Type with charset | Met | JSON, iCalendar and documents' text types carry `charset=utf-8`. |
| 14.4.2 | API answers carry `Content-Disposition: attachment` | **Fixed** | `main.guard`. |
| 14.4.3 | CSP | **Fixed** | No inline script, on every page including the share, guide, Sources, Sharing and Settings pages. See [Deployment defaults](#deployment-defaults). |
| 14.4.4 | `nosniff` | Met | nginx and the API. |
| 14.4.5 | HSTS | Accepted | Your HTTPS proxy's job; the README gives the header to set there. Built-in HTTPS sends it when its opt-in HSTS setting is on (#1177), never on the plain-http port. |
| 14.4.6 | Referrer-Policy | Met | `no-referrer`, so a share link's or a connected source's return address never leaves in a `Referer`. |
| 14.4.7 | Framing controlled | Met | Pages: `frame-ancestors 'none'` and `DENY`. Documents: framed by the app only (`SAMEORIGIN`, `frame-ancestors 'self'`). |
| 14.5.1 | Only needed methods | Met | As 13.2.1. |
| 14.5.2 | Origin not the only access control | Met | Origin is checked in addition to the custom header and the session. |
| 14.5.3 | CORS allow-list | Met | No CORS headers at all. |
| 14.5.4 | Proxy headers only from trusted proxies | Met | See [Deployment defaults](#deployment-defaults). |

## Features since Phase 1

What each added, and how it keeps to the rules above. Each file named has its own tests (CONTRIBUTING lists them).

### Uploads, imports and their history (#19, #20, #24, #38)
- Owners and editors only. Each file is streamed to disk sealed (`crypto.StreamWriter`) under a random name, its
  path kept encrypted; a zip is unpacked on the server under the limits in 12.1 (`server/uploads.py`).
- An import runs in the background on a decrypted copy in a private temporary folder, removed when it ends (one a
  hard stop left, an unzip's, a connected source's and a command-line Apple Health import's too, at the next start,
  before jobs and syncs: only the app's own user's folders, never through a link, never one another process holds as
  in use, `uploads.sweep_plain`, #1537); a failed one saves nothing and tells the person why, encrypted, and is
  logged by type and place only (#203).
- An upload of spreadsheets alone that no importer recognises is refused in the importer's sandboxed child by
  `csv_labs.refusal` (`importers.read`, #1383), which reads the first 16 KB of each file as `detect` does and names the
  columns each lacks and has: at most 3 files, 12 names each, 40 characters a name. That is the uploader's own header
  row, in the job's sealed message, shown to the profile's owners and editors only, never logged
  (`main.QuietTracebacks`), and drawn as words only, never a link (`import-jobs.js` `showFailed`). Tests:
  `tests/test_importer_csv.py` `Refusal`, `tests/test_jobs.py` `test_a_spreadsheet_nothing_reads_says_what_it_lacks`,
  `tests/browser_check.py` `lab_sheet_refusal_1383_check`.
- One whose columns can be matched by hand waits for that instead (`csv_labs.sniff`, #1383): the child sends each
  different header row, up to 5 sample rows and which files have it, checked again in the server (`jobs._check_sniffed`:
  this upload's files alone, each once, lengths, no control or direction characters) and kept sealed in the job's
  summary, shown to owners and editors. What's chosen is checked against that row (`csvmap.check_columns`), and a file
  is read only when its header row is the one matched. Layouts remembered are read by profile, sealed, and an id the
  child names is taken only for one of that profile's. Tests: `tests/test_csv_mapper.py`, `tests/browser_check.py`
  `csv_mapper_1383_check`.
- Undoing an import takes back the corrections, same-result decisions, Costs marks, changes to medications and the like that an uploaded
  Sanguity export brought, on records there before it too, but for one changed or decided again since (`server/brought.py`;
  how many is logged with the undo, no names;
  `tests/test_import_history.py`). The rest of what an export puts back (journal, doses, reminders, bills) stays, and so do the corrections of one loaded
  with `server.manage import`.
- An uploaded export's review names the corrections and changes to medications that change records the profile has, before Save
  (`server/corrected_here.py`): worked out on the server from the profile's own records, the file's titles without
  direction controls and cut, shown as text, and dropped from the job once it's saved or cancelled. No visit prep is read
  for it. Each medication whose reminders or schedule stop by anything the export brings, its records too, is named, however many,
  with a day only where that's right for all its lines (#2139:
  `test_the_review_says_whose_reminders_an_exports_rename_stops`, `test_the_review_says_whose_reminders_anything_else_an_export_brings_stops`). Tests: `tests/test_import_history.py` `test_the_review_names_the_records_an_exports_corrections_change`,
  `test_every_medication_the_save_changes_is_named_however_the_change_finds_it`.
- Undoing an import puts the records back exactly; its raw files stay with the profile, in exports and backups, but
  those of an export loaded with `server.manage import`: undoing it removes the uploads it put back (#1533), all but one
  an import job reads, another import was saved from, or a document is stored in, and never those an earlier load put
  back (#1729).
- An upload too large for the room left in the app's temporary folder (or one that fills it, or the data folder, as
  it's decrypted or unpacked) is answered 507 saying how much room it needs, and the upload stays as it was, to finish
  again or discard (`uploads.no_room`, #1536). Every sealed file, the key file's new key, a backup and the settings
  files are flushed to disk before they're renamed into place, so a power cut leaves the old file or the new one,
  never an empty one (`crypto.write_file`, #1523). Tests: `tests/test_uploads.py`
  `test_a_zip_that_doesnt_fit_the_temporary_folder`, `test_a_file_that_cant_reach_the_disk_leaves_nothing`;
  `tests/test_backups.py` `test_24_writes_reach_the_disk_before_their_rename`.

### Typed-in records, corrections, "same result" and lab-name matches (#27, #33, #96, #23)
- Owners and editors; each change is in the activity log and encrypted. A review's lab-name match is its profile's
  own (#927), applied to nobody else's records, and only to a series the review offered or a test Sanguity's list
  knows; one an admin made before is for every profile. Only admins change or remove one, and they show no result or
  profile (A2). Deleting a profile forgets its own (#591, `labmap.forget_profile`); the delete dialog says so.
- The entries offered with a rename or a change of category (`GET .../edits/similar`, #237) are owners' and editors'
  only, like the corrections themselves: the profile's own entries, by id, as its records already show them. A batch
  is checked against that list when it's saved, so it can only reach the profile's entries that look the same, at
  most 2,000 at once; a category rule moves only entries between the free-form kinds (`edits.MOVABLE`).

### Settings (#35, #36-#45)
- A setting's scope says who changes it: a profile's, its owners and editors; a person's own, that person; the
  install's, admins with their second factor. Values are never logged, only which setting changed. Private ones are
  sealed; the plain ones are listed in `tests/test_security_refresh.py`. Milestone regular expressions are checked.
- The settings that need a restart (`server-settings.json`, #1121): a file that can't be read never puts the defaults
  in force (#1713), which would drop the outbound proxy and raise lowered upload limits. A running server keeps the last
  good values (a start in the same process and a fresh lookup included), refuses a change, a one-setting reset and
  Restart now until it can be read, and leaves the receiver's copy as it was; a server starting with no good copy
  refuses to start, in a sentence saying why and what to do (`server_settings.start`,
  `tests/test_server_settings.py` `test_g_an_unreadable_file_never_loosens_them`).
- The settings saved in the app (#1046): a read that fails keeps the values last read, and with none read yet
  Security's limits are at their strictest and no outside connection is made at all (#1718), never "No outside
  connections at all" off and no host blocked, their defaults; each refusal, the log (once, by the error's type) and
  Outside connections say so, and the values saved apply again by themselves once a read succeeds
  (`settings.saved_values`, `tests/test_outside.py` `test_unreadable_saved_settings_never_lift_a_block_or_the_master_switch`).
  A saved row that reads but doesn't pass its check (or isn't JSON) is read one way for what's in force and for what
  config show, the pages and a change compare with (`settings._read_rows`, #1735), and the log names the setting once,
  never a value. One that guards something takes its strictest value (one of those limits, "No outside connections at
  all" on, or, #1735, each kind of outside connection off: an admin's "off" never turns back on), and Blocked hosts
  keeps the hosts that still pass, or, where it isn't a list of hosts at all, turns "No outside connections at all" on
  (`settings._read_back`, `tests/test_settings.py`
  `test_a_saved_value_that_doesnt_read_back_never_falls_to_its_default`,
  `test_an_outside_kind_saved_off_stays_off_when_its_row_doesnt_read_back`). A sign-in length ends no sign-in:
  without a second factor no shorter limit, the days and idle sign-out at their defaults, the longest and off
  (`settings.ENDS_NONE`, as with none read; `test_a_sign_ins_length_that_doesnt_read_back_ends_no_sign_in`).
  `activity.days` stops the daily activity clean-up until it's saved again, so its default, 365, never deletes for
  good what an admin kept longer; the clean-up reads it from the database as it runs, never a value held from before
  (`activity._prune_now_and_then`, `test_the_activity_clean_up_waits_while_its_days_dont_read_back`,
  `test_the_activity_clean_up_goes_by_the_days_saved_now`). Every other one takes its default until it's saved again;
  saving it on its page puts the row right even with the value in force, and config reset or resetting its section
  takes it away (`test_a_switch_whose_row_doesnt_read_back_is_shown_and_saved_as_in_force`,
  `test_config_reset_takes_away_a_row_that_doesnt_read_back`,
  `test_a_section_reset_takes_away_a_row_that_doesnt_read_back`). The Secure cookie is the one exception to none being
  signed out, and it's accepted: saved as Always behind a proxy that doesn't say HTTPS, a row that doesn't read back
  (or a first read that fails) puts auto in force, so sign-ins aren't found until it reads again. A bad row needs
  write access to the database, a failed first read clears itself, and taking both cookies' names would give up what
  `__Host-` protects. A sign-in provider's switch that doesn't read back
  under Sign in with OIDC only: the sign-in page names `oidc-only off` or saving the switch again (`tests/test_oidc.py`
  `test_the_sign_in_page_when_the_providers_switch_doesnt_read_back`). While none could be read, the sign-in page
  names making the database readable or `oidc-only off`, never saving the switches over the admin's.

### Connected sources and their sync controls (#32, #91, #92, #99, #101, #102, #165)
- Each install registers its own app with each vendor; admins set up and test it in Settings → Install, its client
  secret encrypted. "Waiting for the vendor's review" (#165) only stops anyone connecting it meanwhile.
- Owners and editors connect a profile: OAuth 2 with PKCE, a 256-bit state stored as a hash, single use, bound to
  the session and the profile, 10 minutes. The code is exchanged only at the token endpoint discovery named when it
  was tested, and the token's audience and issuer are checked. Tokens, refresh tokens and dynamic clients' private
  keys are encrypted; disconnecting revokes where the vendor allows and deletes them.
- Choosing what's pulled, fetching a left-out attachment, removing a kind's records and Sync now are editors'; the
  sync's warnings show to viewers as a quieter note. Every contact goes through `net.py` (5.2.6).

### Outside connections (#59, #97)
- `GET /api/outside` lists every host the install may contact and when it did: admins the whole install, owners and
  editors their own profiles, viewers nothing. Hosts are encrypted at rest; never a path, query or token.
- The outbound proxy (#1159, a setting that needs a restart): every outside connection goes through it but a local
  address's (private, loopback, link-local and, since #1554, 100.64.0.0/10), a local name's and the bypass list's
  (`net.Proxy.bypasses`). The permit, the switches and the blocks are checked first, proxy or not (`net.policy`); a
  name goes to the proxy unresolved, so an address block can't apply to it; a Health Link's host is the exception,
  looked up here and checked public first (#1552, below). The proxy's password is write-only and goes only to the
  proxy it was first sent to (#1553). Tests: `tests/test_outside.py` `test_through_the_outbound_proxy`,
  `test_a_notification_server_on_the_carrier_grade_range_goes_around_the_proxy`; `tests/test_server_settings.py`
  `test_d_the_proxy_password_is_write_only_and_kept_for_its_proxy`.
- Off-site backups (#156), its own kind and switch, on by default (`server/settings.py:1379-1382`): only the
  storage host an admin set (`server/offsite_jobs.py:187-210`); turned off, nothing is sent or checked, as
  `net.py` asks `outside.refusal` before anything is sent (`server/outside.py:474-476`).

### SMART Health Links and Cards (#94)
- Pasting a link only reads what it says; fetching needs the editor's confirmation. The key and passcode are never
  stored or logged. HTTPS, public hosts only, caps on size and files; Health Cards' signatures checked against their
  issuer's keys (A9). Only the hosts the page named and the editor confirmed are contacted: a host the link itself
  names beyond its own (a file's location elsewhere, a card's issuer) stops the fetch before anything is sent to it,
  and is named and confirmed first (#919: they were fetched as well, learning the server's address).
- A server that sends its answer slowly is cut off: each request, redirects included, within four times
  `SHL_TIMEOUT`, and the whole link within eight times it (`shl._request`, `shl.LINK_WAITS`, #1550). With an outbound
  proxy, the server looks the link's host up itself, refuses any address that isn't public (100.64.0.0/10 included),
  then asks the proxy for that address (#1552). Tests: `tests/test_shl.py`
  `test_a_server_that_dribbles_is_cut_off_at_the_deadline`, `test_a_link_whose_files_each_come_slowly_is_cut_off_at_the_links_deadline`.

### The provider directory (#93)
- A bundled file searched on the server; no outside lookups, logos shown only as `data:` images.
- Epic's and Oracle Health's lists (#992): downloaded by the server only when an admin asks (Settings → Install → Connected sources →
  Provider directory) or weekly once an admin turns that on (off by default), under a permit for their two hosts
  alone (`outside.for_directory`), each contact in outside_contacts and the install log; at most 512 MB each, read by
  `server/directory/build.py` in a child process (`python -I -B`), the new copy replacing the old in one step. A
  failed, cut-short or wrong download keeps the earlier list. Admin routes only.

### Calendar feeds (#51)
- One per person and profile, for anyone who can view it; minimal by default ("Appointment", "Labs expected"), never
  results, diagnoses or procedures. 256-bit token stored as a hash, shown once, rotated or revoked at once; works only
  while its person can view the profile with an active account. Owners see and revoke everyone's. Throttled per feed;
  wrong tokens per address, without shutting out a working feed (#203). Not logged by nginx or the app (13.1.3).

### The journal, medications and costs (#49, #50, #55)
- Read by anyone the profile is shared with; written by owners and editors; every change logged without its text;
  bodies and cost marks encrypted; in exports and backups. The symptom groups are the sealed profile setting
  `journal.groups`.
- Medication reminders (#162, `med_reminders`): the same, the body (medication, times, days, dates, zone) encrypted,
  the activity log saying only what was done and how many times a day. A calendar feed lists them only while they are
  on, minimal ("Medication") unless its person chose full details; the feed's own rules (above) are unchanged.
- The medication log (#235, `med_doses`): the same again; the activity log keeps the dose's status, never the
  medication or the note. The body says the time zone its time is in (that of the person who logged it, when set), read by
  everyone who can view the profile, as a schedule line's is. A phone's doses arrive with the watch data (Health Auto Export, sealed like the rest of it).
- Your own medications and your changes to the records' (#1091, `med_entries`): the same again, the body (the
  medication's key and every field) encrypted; the activity log says only what was done.
- A medication's supply numbers (#1667, `med_supply`): the same again, the body (the medication's key and name, its
  usual supply, counts, days before, Remind me, not counted) encrypted; the activity log says only which part
  changed (`routes_meds._supply_log`, `server/routes_meds.py:503-504`). Its count is worked out on each read; see
  Refill running low below.
- Costs' tax-year report (#1136): a zip streamed to anyone who can read the profile (nothing in it they can't open on
  Costs), logged as an export with its year. Its names hold only row numbers and dates (`receipts/003-2026-03-21.pdf`),
  never a payee's or a file's name; a CSV cell that would start a formula is written as text. The tax year's first
  month is a plain profile setting (`costs.taxStart`, 1–12). On an HTTPS install, a request the browser makes for a
  picture, a frame or a style is refused (`main.page_or_fetch`, #1484; plain HTTP: A11).

Each section below says, from the code as of 0.3.7 (#1471): what input the feature takes, who can reach it, its
limits, what's encrypted, and the tests that hold it; then its result against the checklist above. Every route is
also in `tests/test_security_refresh.py` with its role (`Routes`), and every column it adds is encrypted or listed as
plain on purpose (`AtRest`).

### The journal's photos (#161)
- **Input:** a picture, the request body of `PUT …/journal/photos`, then named by its entry when that's saved
  (`server/journal_photos.py`). Accepted only as JPEG, PNG or WebP, by the file's own bytes and a walk of its
  structure (a file that isn't a whole picture of its type is refused; SVG, GIF, HEIC and anything else too).
- **Who:** owners and editors send, attach and remove; anyone the profile is shared with sees them; a share link only
  when its owner ticks "Photos in the journal" (each fetched with the token, in the link's dates).
- **Limits:** at most `JOURNAL_PHOTO_MAX_MB` (20; nginx and built-in HTTPS cap the route at 25 MB), six to an entry,
  thirty waiting per profile (abandoned ones swept after a day: whenever a photo is sent or an entry saved, and when
  the app starts, with any file no photo names, #591; a photo's file is removed only once the change that drops it is
  committed).
- **Metadata:** taken out before anything is stored, without decoding the picture: in JPEG every EXIF block (GPS,
  camera make, model and serial, times, thumbnail, maker notes), XMP, IPTC/Photoshop, comments, other application
  blocks (JFXX too), the JFIF header's thumbnail (#1559) and anything after the picture's end; kept: the JFIF header
  (its thumbnail 0 x 0), the ICC colour profile, Adobe's colour flag, and the orientation, written back as an EXIF
  block holding nothing else. In PNG, text chunks, `eXIf` and `tIME`; in WebP, the EXIF and XMP chunks.
- **At rest:** sealed in `profiles/<id>/journal/` under random names; the table holds the file's name, type and size;
  what a photo shows (its alt text) is in the entry's encrypted body. Served inline under the documents' strict CSP
  with `nosniff`, only while an entry lists the photo.
- **Review:** met (5.2.7, 8.3.4, 12.1.1, 12.2.1, 12.3.1, 12.5.2). Checked again for 0.3.7: no finding.
- **Tests:** `tests/test_journal.py` `test_photos`, `test_photo_metadata_taken_out`,
  `test_photo_jfif_jfxx_thumbnails_taken_out`, `test_photos_left_behind_go_at_start_up`,
  `test_a_save_that_fails_keeps_its_photos`, `test_photos_in_export_and_share_links`.

### The journal's spots (#1139)
- **Input:** a spot's name (at most 80 characters, spaces evened out), given as a photo is tagged when its entry is
  saved; `PUT …/journal/spots/{sid}` {name}, `POST …/spots/{sid}/merge` {into}, `DELETE …/spots/photos/{id}`
  (`journal_photos.rename_spot`, `merge_spots`, `untag`).
- **Who:** owners and editors; viewers see each photo's spot in the records; a share link never names a spot.
- **Limits:** a spot and a photo are found only among the profile's own (`journal_photos._spots_with`: another
  profile's id is a 404); a rename to another spot's name is refused (merge them instead); a spot no photo is of goes
  (`tidy_spots`). A save from a page read before someone else's never untags a spot added since (#1206).
- **At rest:** `journal_spots.name` encrypted; who made it and when plain. The activity log says only the action
  (`spot.rename`, `spot.merge`, `spot.untag`), never a name. Export everything carries each photo's spot by name.
- **Review:** met (4.1.3, 4.2.1, 6.1.1, 7.1.2). No finding.
- **Tests:** `tests/test_journal.py` `test_spots`, `test_spots_in_export`,
  `test_a_page_read_before_never_deletes_a_photo_added_since`.

### Family history (#1134)
- **Input:** the records' (FHIR FamilyMemberHistory, a C-CDA's Family History section), read by the importers in
  their child process; and the profile's own entries: a relative (at most 100 characters), a name (100), up to 30
  conditions (each 200, its onset 40), whether deceased, an age at death (40) and a note (2,000); and the hiding of
  one of the records' entries by its key (`server/family.py` `check`, `routes_family.py`).
- **Who:** read by anyone the profile is shared with (in the records); changed by owners and editors only
  (`POST …/family/own`, `PUT`/`DELETE …/family/own/{eid}`, `PUT …/family/hidden`). Not a share-link section; in the
  visit summary and the FHIR export only as the person picks them.
- **Limits:** 64 KB a request; an own entry's key is `own:` and hex only; a change is refused when someone saved it
  since the page read it (`was`, #1563). No count of entries per profile (12.1.3).
- **At rest:** `family_entries.body` encrypted; the activity log says only what was done ("family"), never the
  relative or a condition. Nothing here works out a risk.
- **Review:** met (4.1.3, 4.2.1, 5.1.3, 6.1.1, 7.1.2). No finding.
- **Tests:** `tests/test_family.py` `test_records_own_entries_and_hiding`, `test_a_save_from_an_older_page_is_refused`,
  `test_summary_fhir_export_and_export_everything`, `test_fhir_family_member_history`, `test_ccda_family_history_section`.

### Costs' plan years and bills (#1127, #1128)
- **Input:** a plan year: its start, the deductible and out-of-pocket maximum, the family amounts if wanted; a bill:
  the date of service, the provider (at most 300 characters), the amount, a due date, the claim it's for, and its file
  (`costplan.check_plan`, `costplan.check_bill`; `POST`/`PUT`/`DELETE …/costs/plans` and `…/costs/bills`). A bill's
  file is a document typed in just before (`file_import`), found only among the profile's own records' documents.
- **Who:** owners and editors change them; anyone the profile is shared with sees what Costs shows. Not in share links.
- **Limits:** amounts from $0 to $10,000,000; dates within the calendar's range; at most 100 plan years and 2,000
  bills a profile (an export that would pass either is refused whole); two plan years may not overlap; a bill changed
  since the page read it is refused (`was`, #1563).
- **At rest:** `cost_plans.body` and `cost_bills.body` encrypted (dates, amounts, the provider, the claim's and the
  file's keys); who typed it and when plain. The activity log says only what was done ("of": plan or bill, add,
  change or remove), never an amount or a name. A bill's file is a document of the records, never read for numbers.
- **Review:** met (4.1.3, 4.2.1, 5.1.3, 6.1.3, 7.1.2). No finding.
- **Tests:** `tests/test_costplan.py` `test_3_refused`, `test_6_a_file_and_a_later_claim`,
  `test_6b_a_save_from_an_older_page_is_refused`, `test_9c_an_amount_past_the_largest_number`,
  `test_9e_an_export_holds_the_bills_and_plan_years_a_profile_keeps`.

### Payments files from finance apps and banks (#1164)
- **Input:** an upload (today's routes), `POST …/jobs/{jid}/reread {"choose"}` checked against what the review offered
  (`_payments.check`, refused with `REFUSED`, never echoing), and `PUT`/`DELETE …/settings/costs.paymentChoices`
  (`settings.payment_choices`: known kinds, lists of names, words at most 60 of 40 characters).
- **Who:** owners and editors upload, review, reread, confirm, and see and change the choices on **Profile → Dashboard
  → Costs**. Viewers see the payments kept, never a review, the choices or the row (`readers="editor"`,
  `routes_settings.py`), nor the diagnostic fields.
- **Limits:** `_payments.MAX_ROWS` (50,000) for Firefly III, OFX and QIF; the spreadsheet's 50 MB; `MAX_OFFERED` 500
  names a list; the OFX readers' limits (V5.5); every new regular expression timed by `tests/test_importer_redos.py`.
- **At rest:** only chosen rows are kept; a payee's or memo's run of 9 or more digits, and an account name's of 5 or
  more, is "…" and its last four (#1956); OFX accounts by an HMAC lookup keyed per profile, never their numbers; the
  review's summary and the choices are sealed; the file is deleted at save, at discard, or after 7 days waiting, and
  left out of **Export everything** while it waits (a backup made meanwhile holds it sealed); the history's file names
  lose a run of 9 or more digits the same way, however long ago they were saved (a written date is kept).
- **Logged:** the reread's activity entry is counts only (`{"action": "choose", "importer", "kept", "read"}`); the
  setting's change is logged by its key.
- **Review:** met (5.5, 6.1.3, 7.1.2, 8.3.8). No finding.
- **Tests:** `tests/test_jobs.py` `test_1164_saved_keeps_only_the_chosen_and_drops_the_file`,
  `test_1164_csv_saved_by_words_keeps_only_those_and_drops_the_file`,
  `test_1164_a_long_number_in_a_payments_files_name_keeps_its_last_four`; `tests/test_importer_payments.py`
  `Shared.test_long_numbers_masked`; `tests/test_settings.py` `test_payment_choices_never_in_a_viewers_answers`;
  `tests/test_diagnostic.py` `test_payment_choices_say_only_whether_one_is_remembered`.

### Follow-ups from a visit (#1138)
- **Input:** its words (at most 300 characters), a date or "in N days, weeks or months" (N from 1 to 600) from the
  visit it's about, the record it's about (an id, a title cut at 200 and a day), done or not, and whether its words
  show in the saver's own calendar feed (`followups.check`; `POST`/`PUT`/`PATCH`/`DELETE …/followups`).
- **Who:** read by anyone the profile is shared with (in the records); changed by owners and editors. A calendar feed
  lists each one not done with a date as "Sanguity follow-up", with its words only for one set to show them
  (unticked by default), only in a feed set to full details (#1570), and only in the feeds of the people who ticked
  it, each for their own (#1194, `calendar.words_for`); a save carries only the saver's own choice.
- **Limits:** dates within the calendar's range (#1217); a change from a page read before someone's save is refused
  (`was`, #1563), and Mark done sends done alone (`PATCH`). No count per profile (12.1.3).
- **At rest:** `followups.body` encrypted (its words, date and the record it's about); who and when plain. The
  activity log says only what was done.
- **Review:** met (4.1.3, 4.2.1, 5.1.3, 6.1.1, 7.1.2, 13.1.3). No finding.
- **Tests:** `tests/test_calendar.py` `test_added_from_a_visit_and_listed_in_the_records`,
  `test_its_words_only_in_the_feed_of_who_chose_them`, `test_a_save_from_an_older_page_is_refused_and_done_is_sent_alone`,
  `test_a_date_past_the_calendar`, `test_in_the_export_and_put_back_from_it`.

### Visit prep (#1668)
- **Input:** a kind (question, note, journal entry, lab result, follow-up); its words (at most 1,000 characters); a
  reference (a journal entry's or follow-up's id, or a lab's name, unit and day), checked against this profile's
  records on write; asked or not and an answer (at most 2,000); Only me or shared; a place in the person's list; an
  appointment by its identity, one of the records' upcoming ones; a visit matched (`{id}`, one `visitprep.match_visit`
  offers); done; items carried (`{items, to}`); a follow-up's fields (`visitprep.check_item`, `visitprep.make`;
  `GET`/`POST …/prep`, `PUT`/`DELETE …/prep/{id}`, `POST …/prep/{id}/items`, `PUT`/`DELETE …/items/{iid}`,
  `GET …/prep/{id}/candidates`, `GET …/prep/{id}/match`, `POST …/prep/{id}/carry`, `POST …/items/{iid}/followup`).
- **Who:** every member reads every prep row (its appointment and who made it) and every shared item. A private item is
  only its writer's: 404 to everyone else, owners too. One helper (`visitprep._visible`) filters every read. Viewers
  write only their own items; owners and editors write shared ones too, anyone's, removing them included. Only an
  item's writer makes a shared one private. A prep holding someone else's shared items is removed at once only by an
  owner; an editor can remove those items one by one first, then the prep (each removal in the activity log).
  Removing a prep moves other people's private items to the general prep. A viewer's private write changes nothing
  anyone else sees, the prep's version neither (the kept appointment is refreshed only by shared writes).
- **Limits:** 60 items per prep as each person sees it (another's private items never count, so a refusal never
  reveals them; a prep removed can leave someone's general prep above 60 with their private items moved there, and
  they add again once under it); 200 preps per profile. A change to an item's words or answer from a page read before someone's save is
  refused (`was`, #1563). The path's prep must be this profile's.
- **At rest:** `visit_preps.body` and `visit_prep_items.body` encrypted (words, references, answers, the appointment);
  `private_to`, positions and who and when plain. The activity log says what was done to what kind of item and whether
  it was private, never its words, the appointment or the record; an entry about a private item is marked
  (`activity.PRIVATE`) and read only by its writer, never by another owner, in the log or the export
  (`activity.not_private`).
- **Page** (`www/js/prep.js`, visit-prep 4): every word drawn as text (`el()`), never markup; the prep is read from the
  API when Up next is drawn and as a drawer opens, never kept offline; it shows what the server sends and filters
  nothing, so another person's private item is in no page. "Make it only mine" is offered only on items the reader
  wrote (`mine`), as the server allows. The visit summary page draws the same section (visit-prep 5, `www/js/summary.js`
  `SUM_PREP`), read with the summary's options (`GET …/summary`'s `prep`, the caller's `visitprep.view`).
- **Summary** (visit-prep 5): `print_rows` reads through `_visible`: another person's private item never prints, in the
  preview or the PDF; the PDF's log counts, never words. PREP-2 (schema step 68) moved each questions draft into its
  writer's general prep, private to them: read as its lines (ids below 0, its writer's alone: another person's is a plain
  404, never a 409), written as items on its writer's first change (`visitprep.unfold`). `PUT …/summary/questions` is
  gone.
- **Pull-ins (visit-prep 6):** `visitprep.candidates`: a member's read of this profile's journal, results and open
  follow-ups since the last visit (`visitprep.since`, the summary's since; an appointment's from its day as the records
  list it now); each marked if it's in the prep as the reader sees it (`_visible`), so another person's private
  reference never marks one; it writes and logs nothing, and reads the kept records only when the list is opened.
  Results: one row per lab and unit since then, its newest flagged result (as the summary's out of range rows) else its
  newest, read as its reference reads that day; flagged first; at most 50, as the journal's entries, the rest counted.
  A result added is checked against the kept records read before the write's transaction (`visitprep.kept_records`).
- **After the visit (visit-prep 7):** `visitprep.offers`: a member's read of the visits a past appointment may have been
  (its day, or a day either side with the same provider or place), from the kept records, on demand; a match is set only
  to an offered visit, by an owner or editor. Carry copies items marked not asked that the carrier may change
  (`get_item`, `_visible`; shared ones an editor's), all or nothing, each copy as its original's visibility. A follow-up
  made from an item is an editor's (`followups.check`), only from a question marked asked, about the visit matched; the
  item keeps its id. An Undo's `carried_from` is kept only when it names an item the poster sees (else dropped alike, so an id gone and one hidden read the same)
  (`visitprep._may_carry_from`). Answers to shared questions are seen by every member, as the after view says. Up next's
  and a visit drawer's first read is light (`GET …/prep?results=0`: a result's reference unread, the records never read).
  Logged kinds only, never words or the visit.
- **A missing prep (visit-prep 7b):** a prep whose appointment is no longer in the records and whose day hasn't passed is
  listed in Up next for anyone who sees an item in it (so its listing reveals nothing beyond the prep row every member
  reads), and opens a view of those items, read only. Moving it (`PUT …/prep/{id} {appt_ident}`, one of the upcoming
  appointments with no prep) and removing it (`DELETE …/prep/{id}`, asked first) are the existing routes and roles; Keep
  as it is sends nothing. No records are put together.
- **Export (visit-prep 8):** shared items in data.json's `prep` (`visitprep.for_export`: every read through `_items`, so
  `_visible`); the exporter's own Only me items in `prep/only-me.json`, never another's (none without an account: the
  FHIR export and the command line have none). An uploaded export's `prep/only-me.json` is never written into anyone's
  Export everything, its uploader's neither (`export._uploads_part`), and never read into a review: as the import is
  saved, under the write lock, it's read for the account that uploaded it (`uploads.created_by`), only while that
  account is a member of the profile (`jobs._prep_owner`), its items checked as any export's and written private to
  that account, then the file is taken out of the upload in the same transaction unless another import job uses it
  (`jobs._prep_own`). It's read as every uploaded JSON is: a decrypted copy in a `uploads.plain_folder` (a hard stop's
  left one is removed at the next start, `sweep_plain`, #1537), refused before it's parsed when `json_cost` puts it
  over `JSON_MEMORY` (`importers.common.load_json`, #1186); nested past 100 levels, it's left unread too.
  Nothing tells another member the file is there: the upload's README.txt has no count of it, `GET …/uploads/{id}`
  and the activity log's upload entry leave its path, its count and its bytes out for anyone but the uploader
  (`export.shown_upload`), the import history never names it, an upload holding nothing else ends at once as any
  upload of nothing does (its uploader's own put back and told to them alone), a review it's the only new thing in is new to the uploader alone (`ownFor`),
  and a save that brings nothing else ends for everyone else, the activity log included, as one that brought nothing
  new (`NOTHING_NEW`), the uploader's own items written all the same and told to them alone. A profile keeps at most
  `visitprep.ALL_ITEMS_MOST` visit prep items (twice every prep full), counted as the account written for sees them,
  never with another's Only me items (Ruling 4); past it an export's are left out, counted. One person's
  file never fails anyone's import: one that can't be read, or a group of it that can't be loaded, is left out, the
  rest saved, the file still taken out, and only its uploader is told (`prepOwnNote`). The count of those items and
  that note are on that account's read of the job alone (`summary["prepOwn"]["for"]`), never in the job list, another
  member's read, the shared `restored` or the activity log. All of this holds for an export found by its README.txt
  beside a data.json (`export.exports_in`): a `prep/only-me.json` uploaded without them is an ordinary uploaded file,
  in the upload like any other, never read as anyone's own items. Loading an export again finds an item the loader
  sees already by its writer and moment: a shared item made Only me here since is then shared again by the export's
  copy, as any item the export holds comes back as the export has it (review M2, accepted). The command line leaves the file out
  (`export.LEFT_OUT`), and an upload put back from an export never keeps one (`export.ONLY_ME_IN`). A matched visit goes
  out as `{t, title}`, never this install's record id; references come back only through what the same load put back.
- **Review:** the follow-ups' ASVS items (4.1.3, 4.2.1, 5.1.3, 7.1.2). No finding.
- **Tests:** `tests/test_visitprep.py` `ExportRestore` (`test_for_export_gives_shared_and_the_readers_own_only`,
  `test_own_items_need_an_account`, `test_a_second_restore_adds_nothing`, `test_references_remap_or_drop`);
  `tests/test_export.py` `PrepExport` (`test_an_owners_export_holds_the_shared_preps_and_their_own_only`,
  `test_round_trip_with_two_accounts_private_items`, `test_before_the_save_no_other_editor_exports_it`,
  `test_the_only_me_file_leaves_the_upload_once_saved`, `test_an_uploader_no_longer_a_member_gets_none`,
  `test_the_command_line_brings_back_shared_items_only`, `test_an_upload_put_back_by_the_command_line_keeps_no_only_me_file`,
  `test_a_hand_made_only_me_file_is_refused_whole`, `test_fhir_has_no_prep`); `tests/test_visitprep.py` `test_who_changes_which_item`, `test_anothers_private_item_is_in_no_reply_and_no_log`,
  `test_a_prep_or_item_not_of_this_path`, `test_references_are_checked_against_the_profile`,
  `test_others_private_items_outlive_a_prep_removed`, `test_a_save_from_an_older_page_is_refused`,
  `test_anothers_private_item_is_not_in_the_owners_log_nor_export`, `test_a_viewers_private_write_leaves_the_prep_as_others_see_it`;
  `test_each_item_says_whether_the_reader_wrote_it`, `PageReads`, `DraftLines` (`test_another_persons_draft_is_not_there`,
  `test_a_stale_edit_writes_nothing`), `ForTheSummary`, `DraftsMoved`; `tests/test_summary.py`
  `test_another_persons_private_items_never_print`, `test_the_prep_section_prints_questions_with_boxes_notes_and_mentions`,
  `test_the_old_questions_id_is_the_prep_section`, `test_the_draft_route_is_gone`; `tests/test_security_refresh.py`
  `test_visit_prep_a_viewers_own_and_an_editors_shared`, `test_visit_prep_candidates_are_a_members_read`;
  `tests/test_visitprep.py` `Candidates` (`test_only_what_the_reader_sees_is_marked_in`, `test_reading_them_writes_nothing`);
  `tests/test_visitprep.py` `AfterTheVisit` (`test_anothers_private_item_is_in_no_after_reply_nor_log`,
  `test_reading_the_offers_never_puts_the_records_together`); `tests/test_security_refresh.py`
  `test_visit_prep_after_the_visit_reads_and_writes`; `tests/test_visitprep.py` `MissingPreps`
  (`test_a_missing_prep_moves_with_what_it_holds`, `test_moving_or_removing_a_missing_prep_never_puts_the_records_together`);
  `tests/browser_check.py` `prep_drawer_check`, `prep_summary_check`, `prep_pull_check`, `prep_after_check`, `prep_missing_check`,
  `prep_export_check`, `prep_demo_check`.

### Refill running low (#1667)
- **Input:** a current medication's grouping key, in the body and never the path (`routes_meds.SupplySet`,
  `SupplyCount`, `SupplyWas`, `server/routes_meds.py:469-491`), so no request line names a medication; a usual days'
  supply (whole, 1-400), a usual quantity (above 0, at most 100,000, a unit of 1-40 characters), days before (whole,
  1-60), Remind me and not counted (true or false only); a count's day (a real day, no later than the person's today,
  with a day's grace for a browser ahead of the server, `routes_meds.add_supply_count`, `server/routes_meds.py:554`),
  its amount left (0-100,000) and unit (`med_supply.clean`, `server/med_supply.py:99-130`). A number is taken as sent,
  never text or true (422, `routes_meds.Number`, `server/routes_meds.py:461`); one out of bounds is refused in words
  (400, `med_supply.SAYS`, `server/med_supply.py:23`). Only a current medication of this profile (the records list it,
  its latest listing open, not hidden: `routes_meds._supply_med`, `server/routes_meds.py:494-500`), else 404; a count
  is removed by its place, checked against the row's version (`stale.held`, `server/routes_meds.py:576`).
- **Roles:** every member reads each current medication's count (`GET …/medications/supply`,
  `routes_meds.list_supply`, `need(…, "viewer")` at `server/routes_meds.py:520`); owners and editors set its numbers
  and note or remove counts (`main.need`, `server/main.py:912-926`, called with `"editor"` before the medication is
  looked at: `server/routes_meds.py:531`, `:552`, `:570`); anyone else signed in gets 404 ("No such profile.",
  `server/main.py:922`), and a request with no session gets 401 (`main.any_user`, `server/main.py:835-840`, through
  `main.user`); every change needs the page's header (`main.guard`, `server/main.py:617`, refused at `:645`).
- **Stored:** `med_supply.body`, encrypted on every write (`med_supply._enc`, `server/med_supply.py:43-44`): the routes
  write it only through `med_supply.put` (`server/med_supply.py:158-170`); a rename's move (`medications._move` and
  `back`, `server/medications.py:1087`, `:1192`) and an export's restore (`server/export.py:1129-1131`) use `_enc` too; and
  it is sealed again on a key change as one of `atrest.FIELDS` (`server/atrest.py:108`). Who set it and when are plain.
  In no share link: a link shows records, and this is the person's own count (`share_links._build`,
  `server/share_links.py:471-628`, reads no "supply").
- **Logged:** each change as `"medication"` with the part that changed (`supply.usual`, `supply.lead`,
  `supply.remind.on` or `.off`, `supply.uncounted` or `supply.counted`, `supply.count.add` or `.delete`), never the
  medication, an amount or a day (`routes_meds._supply_log`, `server/routes_meds.py:503-504`, from
  `med_supply.changes`, `server/med_supply.py:202-216`); nothing when nothing changed (`routes_meds.set_supply`,
  `server/routes_meds.py:540-544`), and nothing in the demo (`activity.log`, `server/activity.py:216-217`).
- **Older pages:** a change of the numbers and a count's removal carry the row's version (`was`, #1563, `stale.held`
  in their transaction: `server/routes_meds.py:539`, `:576`; `server/stale.py:32-35`); a save by someone else since
  is refused (409). A count added carries none: it adds, and changes nothing anyone saved.
- **Words:** no advice: every refusal (`med_supply.SAYS`, `NO_MED`, `NO_COUNT`, `server/med_supply.py:23`, `:175-176`)
  and the count's words (`supply.WORDS`, `server/supply.py:34`) pass the deny list ("take", "should", "must",
  "need to", "overdue", "missed", "refill now", "due").
- **Compute:** the count is worked out on each read (`routes_meds.list_supply`, `server/routes_meds.py:523`, through
  `supply.estimate`, `server/supply.py:410`), from the kept records (`records.served`, `server/records.py:2156`,
  outside a transaction: `server/supply.py:423-427`). The read never calls `records.assemble`; `records.served` builds
  the records again only when they changed since they were last kept, as for every reader (`records._entry`,
  `server/records.py:2020-2053`). One profile's arithmetic runs over at most 400 days (`supply.WINDOW`,
  `supply.CAP_DAYS`, `server/supply.py:27`, `:30`).
- **Demo:** the read is allowed; the three writes are hidden (404), as every editor's write is (`route_policy.DEMO`,
  `server/route_policy.py:147`, `:252-254`).
- **Calendar feed (refill 6):** each current medication with Remind me on (`med_supply`'s flag, set by owners and
  editors) is an all-day event in every feed of the profile that lists medication reminders (`calendar.build`,
  `server/calendar.py:585`; `supply.feed_events`, `server/supply.py:511`): "Sanguity refill", and only in a feed whose
  own person chose Full its name and end day (`supply.feed_said`, `server/supply.py:488`, control characters left
  out); never a dose, amount, unit or instruction. Its UID is the keyed hash of `supply|` and the medication's key
  (`calendar._uid`, `server/calendar.py:476`). A profile with no row with Remind me on is never counted for a feed.
- **Notifications (refill 7):** for each person who turned Running low on for the profile (any member, for themself),
  once per medication with Remind me on and end day, from 09:00 on the first of its days before the end
  (`notify.due_refills`, `server/notify.py:704`; `supply.remind_due`, `server/supply.py:519`); the medication named only
  for a person who ticked Say which medication; counted at most hourly a profile unless its records, day or people
  changed; a profile whose count fails, or whose medication's name can't be looked up (the generic words go then),
  stops nothing and is logged by the error's type alone.
- Tests: `tests/test_supply.py` `Routes` (`test_a_viewer_reads_each_current_medications_count`,
  `test_reading_it_never_puts_the_records_together`, `test_an_editor_or_owner_sets_its_numbers`,
  `test_numbers_refused_in_words`, `test_a_change_from_an_older_page_is_refused`,
  `test_a_count_noted_removed_and_noted_again`, `test_only_a_current_medication`,
  `test_a_viewer_reads_only_and_every_change_needs_the_pages_header`), `Changes.test_no_words_of_advice_in_the_routes_refusals`,
  `Clean.test_no_words_of_advice_in_its_settings`, `Clean.test_an_integer_no_float_holds_is_refused_in_words`,
  `Profile.test_supply_settings_are_sealed_and_one_a_medication`;
  `tests/test_security_refresh.py` `test_medication_supply_read_by_a_member_set_by_an_editor`;
  `tests/test_demo_mode.py` `test_medication_supply_is_read_and_its_numbers_hidden`; `tests/test_activity_words.py`
  `test_a_medications_supply_entries`; `tests/test_calendar.py` `Supply` (`test_minimal_says_only_sanguity_refill`,
  `test_each_persons_own_feed_says_what_they_chose`, `test_its_uid_kept_as_a_new_fill_comes`) and `tests/test_supply.py`
  `Count.test_the_feeds_words`.

### Records requests (#1133)
- **Input:** who it went to (at most 200 characters), how and when it was sent, the rule (US HIPAA, UK/EU GDPR, or
  the person's own days, 1 to 365), the extension, the status, the records and format wanted (300), the name for the
  letter (200) and a note (2,000) (`rec_requests.check`); and the import it's linked to
  (`PUT …/requests/{rid}/import`), found only among the profile's own imports (`rec_requests.link`).
- **Who:** read by anyone the profile is shared with; changed by owners and editors. A calendar feed lists each one
  waiting or extended on its due day as "Sanguity records request", with who it went to only as follow-ups show their
  words (#1194, #1570). The letter is made in the browser and never sent anywhere by Sanguity.
- **Limits:** dates within the calendar's range; a change from a page read before someone's save is refused (`was`,
  #1563). No count per profile (12.1.3).
- **At rest:** `records_requests.body` encrypted; the linked import a plain id, set to NULL when that import is undone,
  and left out of Export everything. The activity log says only what was done, never who it went to.
- **Review:** met (4.1.3, 4.2.1, 5.1.3, 6.1.1, 7.1.2). No finding.
- **Tests:** `tests/test_calendar.py` `test_linked_to_an_import_and_undone_with_it`,
  `test_who_it_went_to_only_in_the_feed_of_who_chose_it`, `test_encrypted_and_in_the_export`,
  `test_a_save_from_an_older_page_is_refused`, `test_a_date_past_the_calendar`.

### Appeals of claims (#1673)
- **Input:** `POST …/appeals` {claim: the claim's event id, rule, level, status, care, days, outcome, denied, filed,
  decided, prev, amount, ref, note, links}, or `{of: "bill", bill: the bill's id, …}`; a claim and a bill never both
  (`BILL_NO_CLAIM`, `CLAIM_NO_BILL`); `PUT …/appeals/{aid}` the same but the claim, with `was`; `DELETE
  …/appeals/{aid}`; `PUT …/appeals/{aid}/show` {show, show_others} (`extra: forbid`). The models refuse any other
  field (`extra: forbid`); `appeals.check` refuses an unknown key too,
  and holds each field to its list (rule, level, status, care, outcome), the dates to the calendar's range
  (`calendar.within`; an export's to any real date, `calendar.any_day`), the amount to `costplan.amount` ($0 to
  $10,000,000), the plan's reference to 100 characters and the note to 2,000, the person's own days to whole numbers
  1 to 365.
- **Who:** read by anyone the profile is shared with (in the records, as `appeals`, and `GET …/appeals`); added,
  changed and removed by owners and editors (`need(…, "editor")`): a viewer's write is 403, a non-member's anything
  404 "No such profile.". Every id is resolved within the profile, else 404: the claim (an event of the profile with a
  cost row, `appeals.claim_key`, kept as its key), the appeal, the level before (`prev`: this profile's appeal of the
  same claim, not itself, `appeals.check_prev`; an export's held to the same, else dropped), and the documents a
  Remove's Undo links again (`relink_plan`); (claim appeals 3) a dispute's bill is resolved within the profile
  (`appeals.bill_here`, else 404). A removed bill's dispute keeps the id (never reused: AUTOINCREMENT) and is listed
  with `billGone`. An export's bills are remapped through `idmap`; one it didn't bring is none, never a bill of this
  install. A link from Documents goes through `doccat.ref_of`, which finds the
  appeal only in the profile's own rows. A member's own choice for their own feed is any member's (`need(…,
  "viewer")`, `calendar.keep_words_choice`): an owner's show_others false ends the others', and no one makes
  another's; a Remove's Undo carries the remover's own choice alone (`show`), never who else chose it. Never in a
  share link or Household. In calendar feeds, the home network's and the internet's alike, on its next date as
  "Sanguity appeal"; its words (what the date is, who the claim was from) only in the Full feed of the person who
  chose them (`appeals.feed_events`), never its note, reference, amount, rule or level.
- **Limits:** 500 appeals a profile (`appeals.MOST`; an export of more, or one that would take the profile past them,
  is refused whole); a change from a page read before someone's save is refused (`was`, #1563).
- **At rest:** `claim_appeals.body` encrypted (in `atrest.FIELDS`, so key rotation re-encrypts it); only the names and
  times of who added or changed it plain (`PLAIN`). The activity log keeps an edit on Costs with what was done (`{"action":
  "cost", "of": "appeal", "change"}`; a dispute is logged as `"of": "dispute"`), never a provider, amount, reference,
  date, note or bill id; the diagnostic report a
  count. The anonymiser cleans an appeal's reference as an identifier, and its note as any note. Who chose its words
  (`show_for`) in the encrypted body, never exported; a choice is logged as "show" only when it changes anything, with
  `"others": true` when an owner's `show_others: false` ended someone else's.
- **Not advice:** the dates are worked out from `appeals.RULES` alone, each row with its source; the app never says
  whether to appeal or what the outcome may be.
- **Review:** met. No finding.
- **Tests:** `tests/test_appeals.py` (`Kept.test_encrypted_and_in_no_share_link`, `Routes.test_roles`,
  `Routes.test_the_claim_is_this_profiles`, `Routes.test_the_level_before`, `Routes.test_logged_as_a_costs_edit_without_words`,
  `Export.test_a_hand_made_level_before_is_held_to_the_routes_rule`, `Counts`, `PageReads`; claim appeals 2: `Feed` (7:
  "Sanguity appeal" by default, the words only in the chooser's own Full feed and the same over the internet, which
  appeals on which dates, any member's own choice and an owner's end of others', Undo carrying only one's own, an
  imported provider's line breaks escaped in the feed),
  `Kept.test_a_choice_is_kept_and_a_change_keeps_it`, `Kept.test_who_each_claim_was_from` and `PageReads` (+4));
  `tests/test_anonymise.py` `test_an_appeals_reference_and_note_are_cleaned`; `tests/browser_check.py` `appeals_check`
  (a viewer's drawers with nothing to change, the words checked for should, must and deadline), `demo_appeal_check`,
  `appeals_costs_check` (Costs' chips, Which claims, the Appeals card, the Summary's line, Show its words and its
  refusal, Draft a letter, a viewer's own choice) and `demo_appeals_costs_check`; claim appeals 3, disputes of bills:
  `BillRules`, `Disputes`, `Kept.test_a_dispute_finds_its_bill`, `Feed.test_a_bill_dispute_in_the_feed`,
  `Export.test_a_dispute_round_trips_with_its_bill_remapped` and `Export.test_a_hand_made_disputes_bill_is_mapped_or_dropped`,
  `PageReads` (+3), `tests/test_anonymise.py` `test_a_disputes_bill_id_is_kept`, `tests/test_activity_words.py`
  `test_a_dispute_of_a_bill`, `tests/browser_check.py` `appeals_bills_check` and `demo_bill_dispute_check`.

### Key documents (#1135)
- **Input:** `PUT …/keydocs` {event, kind, kept}: the event's id, one of six kinds, and where it's kept (at most 200
  characters); `DELETE …/keydocs/{event}` (`doccat.clean`, `routes_keydocs.py`).
- **Who:** owners and editors mark; anyone the profile is shared with sees the marks in the records. The event must be
  one of the profile's own (`edits._event`: else 404). Not in share links; the emergency card says "<kind>: on file
  (kept at ...)", never the document.
- **Limits:** a mark is one catalogue row a document. A `keyDocs` setting (from before DOC-2, a settings import or a
  restore) holds at most 100 marks, each key at most 400 characters (`keydocs.check`), and is moved into the catalogue
  as it's stored (`settings.put`, `doccat.move_profile`), or once at start-up (`doccat.move_keydocs`). A mark made in
  the app is refused past 100 key documents too (`doccat.change`), so a later settings import or restore is never
  refused for it. A document has one legal kind: of two marks of one file the first record's is kept, and the other goes
  into the document's note as one line (never cutting the person's own words), named in the log by profile number only.
- **At rest:** since DOC-2 (#1401) a mark is the document's sealed row of the documents' catalogue (`doc_catalog`, Kind
  "key", found by a keyed hash of its record's key); each change is logged as a documents change
  (`{"change": "details", "count": 1}`, never the document or where it's kept).
- **Review:** met (4.1.3, 4.2.1, 5.1.3, 6.1.1, 7.1.2). No finding.
- **Tests:** `tests/test_keydocs.py` `test_check`, `test_1_mark_change_unmark`,
  `test_2_follows_a_reimport_and_goes_in_the_export`; `tests/test_doc_catalog.py` `Move`,
  `DetailsRoute.test_a_key_document_counts_toward_the_cap`.

### Insurance cards (#1137, #1168)
- **Input:** a plan's fields (its name at most 120 characters, the member ID and group number 60 each, up to 4 phone
  numbers, its kind and order, the policyholder, its dates, the pharmacy numbers, the payer ID, a website kept only as
  an `http(s)://` address, the plan years it's linked to) (`insurance.check`); a photo of each side, the request
  body of `PUT …/insurance/{id}/front` or `/back`, checked and cleaned as a journal photo is (above); and (#1168) a
  photo sent to `POST …/insurance/read`, read by text recognition on this server and kept nowhere.
- **Who:** owners and editors add, change and remove plans and photos, read a card and get the records' suggestions;
  anyone the profile is shared with sees them; a share link only when its owner ticks "Insurance cards" (every plan,
  whatever the dates, each photo fetched with the token).
- **Limits:** at most 10 plans a profile; photos as the journal's (25 MB at nginx and built-in HTTPS); reading a card
  is one at a time, at most 60 seconds, under text recognition's limits (below); a plan changed since the page read it
  is refused (`was`, #1563). The photo is of the card alone: the page crops it before sending, so the original never
  leaves the device.
- **At rest:** `insurance_plans.body` encrypted; photos sealed under random names in `profiles/<id>/insurance/`, any
  file no plan names removed at start-up. A member ID is never logged: the activity log says only that a plan was
  added, changed or removed, or which side's photo was put on or taken off; a card read is logged only as read.
- **Review:** met (4.1.3, 4.2.1, 5.1.3, 6.1.1, 7.1.2, 12.1.1, 12.2.1). No finding.
- **Tests:** `tests/test_insurance.py` `test_add_change_remove_and_who_may`, `test_what_cant_be_saved`,
  `test_member_id_encrypted_and_never_logged`, `test_photos_checked_cleaned_replaced_removed`, `test_read_the_card`,
  `test_suggestions_from_records`, `test_share_link_only_when_ticked`, `test_a_save_from_an_older_page_is_refused`.

### The emergency card (#1126, #1162, #1697)
- **Input:** the card as made in its editor (`PUT …/emergency` {card, was}; `POST …/emergency/preview`): its
  sections, each at most 40 lines of 300 characters, control characters, lone surrogates and bidirectional controls
  dropped (#1561) (`ecard.check`); up to 5 sections of one's own (#1697: `custom-1` to `custom-5`, a heading of 1 to
  40 characters cleaned the same way; any other id, or one without a heading, dropped; their lines never from a
  suggestion); for its PDF, the paper and form (fixed choices) and the QR code's rows of 0 and 1,
  21 to 177 a side, drawn only when the text they're said to encode is the saved card's QR text
  (`routes_emergency._modules`); the server doesn't decode the rows, and the PDF goes only to whoever asked for it.
- **Who:** anyone the profile is shared with makes its files (the PDF and the lock-screen image) from the saved card;
  owners and editors see the records' suggestions and save it. No share link and no address opens it without
  signing in.
- **Limits:** 64 KB a request; a save or a PDF from a page that read an older card is refused (#1192); a card at the
  editor's limits makes its PDFs in a second or two (#1557); the PDF is made in memory, streamed, `no-store`.
- **At rest:** the sealed profile setting `emergency.card`. Each file made and each save is logged ("emergency":
  which file, or saved), never what's on it (not a heading of one's own either). Nothing goes on the card by itself:
  the records only suggest.
- **Review:** met (4.1.3, 5.1.3, 5.3.1, 6.1.1, 7.1.2, 8.1.1). No finding.
- **Tests:** `tests/test_emergency.py` `test_card_checked`, `test_2_nothing_automatic_the_records_suggest`,
  `test_3_saved_placed_and_changed_since`, `test_4b_control_characters_are_dropped_from_the_card`,
  `test_4c_a_lone_surrogate_in_any_text_is_a_400_not_a_500`, `test_7_only_signed_in`, `test_9_changed_since`,
  `test_a_card_at_the_editors_limits_makes_its_pdfs_in_seconds`, `test_sections_of_ones_own_checked`,
  `test_a_heading_is_1_to_40_characters_of_text`, `test_a_card_saved_before_is_as_it_was`,
  `test_9z_sections_of_ones_own_saved_read_back_and_exported`.

### Notifications (#1130)
- **Input:** an admin's notification server (the install setting `notify.url`) and its access token (letters, digits
  and signs only); each person's choice per profile they can see and per kind (`results`, `doses`, `refills`) and Say
  which medication (`refills_named`, only beside `refills`, off with it: `notify.choose`, `server/notify.py:446`; 409 at
  `server/routes_notify.py:127`; `PUT /api/me/notify` {profile, kind, on}: `need(..., "viewer")`), Make a new topic, and
  a test (`server/notify.py`, `routes_notify.py`).
- **Who:** each person for themself; the server, the token (after the fresh check) and Test, admins. A notification
  goes only to the topic of each person who turned that kind on for the profile and can still see it; an opt-in ends
  with the access it was made with (#1571).
- **Limits:** nothing is sent until an admin sets a server; HTTPS unless the server is on the local network
  (`settings.notify_url`, 100.64.0.0/10 included, #1554); a test at most every 10 seconds a person; each notification
  made once per person, tried a few times, then dropped and logged without its words; a running-low one that never went
  through is tried again, a day at a time, while its medication is still running low, and never once sent
  (`notify._again`, #1667). Every contact through the
  gateway to the server's host alone; the token goes only to the origin it's for (#1553).
- **What's sent:** `notify.message` makes the only words a notification may have, from its kind and the profile's
  name ("Sanguity: a dose is due for Ben"): no result, medication, amount or time. One detail, by a person's own choice
  per profile: Say which medication makes *their* running-low notification name the medication ("Sanguity: ‹medication›
  is running low for Ben", `notify.message`, `server/notify.py:315`: cleaned, at most 60 characters), looked up as it's
  sent (`_refill_med`, `server/notify.py:742`), never stored; the key holds a keyed hash of the medication's key and the
  end day (`_refill_tag`, `server/notify.py:697`). With ntfy's iPhone relay (`upstream-base-url`), the relay gets only
  "New message", the message's ID and a hash of the topic's address (ntfy's documentation); the words come from the
  install's own server. The profile's name does reach the notification server, which is the install's own.
- **At rest:** each person's topic (24 random characters) encrypted, made new when the server's origin changes, at a
  password or second-factor reset, and at signing out other devices (#1558 marks it); the token encrypted in meta,
  never given to a page.
- **Review:** met (4.1.3, 5.2.6, 6.1.1, 7.1.1, 9.2.1). No finding.
- **Tests:** `tests/test_notify.py` `test_nothing_is_sent_or_contacted_before_a_server_is_set`,
  `test_https_only_unless_the_server_is_on_the_local_network`, `test_the_server_its_write_only_token_and_test`,
  `test_the_token_change_needs_the_fresh_check`, `test_each_person_opts_in_per_profile_they_can_see_and_per_kind`,
  `test_an_opt_in_ends_with_the_access_it_was_made_with`, `test_someone_without_access_never_gets_one`,
  `test_only_the_allowed_words_ever_reach_a_payload`, `test_another_server_makes_every_topic_new_asked_first`;
  and `Refills` (`test_the_key_names_no_medication`, `test_say_which_medication_names_it_for_that_person_alone`,
  `test_say_which_medication_only_beside_running_low`, `test_the_words_name_a_medication_only_for_say_which_medication`,
  `test_zz_only_the_allowed_words_ever_reach_a_payload`).

### Text recognition (#1129)
- **Input:** every imported document of a type it reads (a PDF or a picture), which may be hostile: a PDF opened by
  pypdf in a process of its own with a memory limit, its pages' text layer used where there is one; a picture measured
  from its own headers the way Tesseract's libraries decode it (a TIFF's first width and height, every frame of a GIF,
  #1477) before Tesseract runs on it, with no shell, the picture on its standard input, at a lower priority, one core
  (`server/ocr.py`). And an admin's language file (`PUT /api/settings/install/ocr/languages/{name}`): its name a
  language code's, its structure checked, its own settings cut to recognition's, then a trial run. And, for a person who asks
  for a lab report's results (scanned-lab-results, #1672), the same document read again by `ocr.layout` with Tesseract's
  TSV: parsed by fixed columns, a word's control and space characters removed and cut to 200 characters.
- **Who:** a document's text and the search of documents' text, anyone the profile is shared with (the search a POST,
  so the words looked for are in no address); the Documents page's search also answers a 120-character snippet around
  the first match for each document found (asked with `snippets`), only to those who can open the document; a search
  isn't logged as an open, its snippet neither (documents design §5.3); languages, admins, after the fresh check; a download only while an
  admin has turned `ocr.downloads` on, through the gateway to the tesseract-ocr project's host alone.
- **Limits:** a document at most 200 MB, 20 pages and 300 seconds; a run at most 120 seconds and 1.5 GB; a page's
  picture at most 60 million pixels; a TIFF directory at most 1,000 entries; text kept at most 200,000 characters; a
  language file at most 64 MB (65 MB at nginx); a document whose reading was begun twice is marked failed.
  A page's TSV at most 8 MB and 20,000 words (more: the page isn't read); one such read at a time; its page pictures
  held in memory while it reads, PNG or JPEG by their own bytes, 25 MB each and 100 MB a document, then sealed beside the
  preview (`previews/{pid}/{jid}.p{n}`, `crypto.write_file`) and gone with it, shown only to the profile's editors and owners
  while the read waits in its review (`GET …/jobs/{jid}/scan/page/{n}`: the type from the decrypted bytes, `no-store`,
  `nosniff`, the documents' content security policy; nothing new stored, nothing logged). A page's lines at most
  200,000 characters, each gap or indent at most 200 spaces (more: the page isn't read, `none` "words"), and so is a
  text page's layout text over that; the TSV is held whole (bounded by the pixel cap and the run's 120 seconds)
  before the 8 MB check. What the reading child gives back of such a read (`scan_labs`, its rows and the lines not
  read) is passed on only in the shape `importers._scan_ok` checks: at most 5,000 rows and 5,000 lines, each field's
  type fixed, words at most 200 characters, a line's text 2,000, a reason's 300; else the job fails in words. The
  server checks the child's answer again (`jobs._read`): that shape, and that every result its data would save is one of
  its rows (`importers._scan_covers`), so a forged child can't save a value never listed to check. Its states are the
  server's own, and `jobs.confirm` refuses (409) a scanned read while anything is "to check", or its summary holds no
  scan to tell.
- **At rest:** `document_text` encrypted; nothing decrypted is written to disk; a document read by its text is logged
  as opened.
- **Review:** met (5.3.8, 6.1.1, 12.1.1, 12.2.1, 12.3.3). 5.3.8 corrected below: the app runs Tesseract and its own
  readers, never a shell.
- **Tests:** `tests/test_ocr.py` `test_b_a_scanned_picture_is_read_and_its_text_kept_encrypted`,
  `test_h_large_pdfs_are_capped_by_pages_and_time`, `test_lc_a_pictures_size_is_the_one_tesseracts_libraries_decode`,
  `test_ld_every_frame_of_a_gif_is_measured`, `test_lb_a_crafted_pnm_header_is_measured_in_linear_time`,
  `test_la_a_document_read_by_its_text_is_logged_as_opened`, `test_m_importing_a_language_file_is_checked`,
  `test_na_a_language_files_own_settings_are_cut_to_recognitions`, `test_o_downloading_a_language_only_when_turned_on`;
  `tests/test_scan_labs.py` `test_only_whole_word_rows_are_taken`, `test_a_words_text_is_cleaned_and_cut`,
  `test_more_than_twenty_thousand_words_is_none`, `test_twenty_thousand_words_quickly`,
  `test_which_pages_keep_a_picture`, `test_nothing_is_left_on_disk`, `test_a_forged_scan_is_refused`,
  `test_a_scan_out_of_shape_in_any_part_is_refused`, `test_the_childs_scan_is_checked_again_in_the_server`,
  `test_a_result_never_listed_to_check_is_refused`, `test_a_marked_row_is_never_confirmed_without_its_decision`,
  `test_a_scan_jobs_review_without_its_scan_is_refused`, the classes `Marks` and `Tolerant`;
  the Documents tab's list (#1399): `tests/test_documents.py` `test_roles`, `test_not_logged`, `test_listing_reads_no_file`,
  `test_search_snippets`.

### Adding and deleting documents (#1400)
- **Who:** editors and owners of the profile (`POST /api/profiles/{pid}/documents/add`, `need(..., "editor")` in the
  route): a viewer is refused (403), an account the profile isn't shared with finds no profile (404), no session 401.
  Hidden in the demo; not on the sharing port; CSRF by `main.guard` as every write. The files are those of a ready
  upload of the same profile, sent by the upload routes as any upload; another profile's upload is "No such upload."
  (404).
- **What is checked**, each file before anything is stored (`server/doc_add.py`): its size from the upload's manifest
  before a byte is read (empty, or over the smaller of the upload's cap and the text reader's 200 MB: refused); its
  type from its bytes, never its name (a PDF, a JPEG with a frame header or a PNG with its `IHDR`; anything else, a
  HEIC or AVIF photo included, refused in words); a picture's size from its own header (over 60 million pixels
  refused), then its metadata taken out (`journal_photos.strip`), which is what is stored; a PDF opened only in the
  PDF reader's own process (`ocr.pdf_count`), one protected by a password, damaged or of no pages refused, and with
  no PDF reader nothing added (503). One document of pages takes JPEGs alone, at most 100. At most 100 files an Add,
  their PDFs checked within 120 seconds altogether; the route is a plain function, run in the server's worker threads,
  never on its event loop. The same file twice in one Add is refused naming the first. A file already here is found by
  its keyed hash (`documents.sha`, an HMAC of the stored bytes keyed from the pepper) within the profile only, under
  the write lock, and refused (409) naming the document it matched, or saying it's on a record that's hidden. All or
  nothing: a refusal adds no import, no record, no document and leaves no new file; each refusal is answered in words
  with its status, never a 500. An Add sent twice with the same `X-Sanguity-Once` key is answered once (`once.py`).
- **Delete** (`DELETE /api/profiles/{pid}/documents/{doc}`, `need(..., "editor")` in the route, the same refusals by
  role; hidden in the demo): only a document listed for the profile that is its import's alone, an Add's or a letter
  or document typed in by itself (`doc_add.why_not`); it undoes that import (`history.undo`), which removes its
  record, its row, its recognised text and the upload holding its sealed file, in one transaction, the folder once it
  commits. A document that came with an import holding other records (a portal's, an export's, a save of other
  records), one a record of another import links to, and a bill's or payment's file on Costs (found by the records
  the bills and receipts point at, never by the document's Kind) are refused (409) in words and left as they are,
  asked again under the undo's write lock (`history.undo`'s `check`), so a bill or a link added in between refuses
  it; an id not the profile's, or already deleted, is "No such document." (404). The Documents list says which can
  be deleted (`delete`: "ok", "import", "bill" or "linked"). The import history's own Undo has no such check: undoing
  a typed-in bill's file there still leaves the bill without it, as before.
- **At rest:** each document an import of its own with its file sealed in an upload of its own, as any import's; the
  keyed hash is the only plain column.
- **Logged:** the Add, in its transaction, as a count only (`documents` {"change": "add", "count"}): no title or file
  name; a Delete, in the undo's transaction in place of its entry, the same way (`documents` {"change": "delete",
  "count": 1}).
- **Review:** met (12.1.1, 12.2.1, 12.3.3, 4.2.1, 7.1.2).
- **Tests:** `tests/test_documents_add.py` `Routes.test_roles`, `test_a_plain_def_never_on_the_event_loop`,
  `test_logged_as_a_count`, `test_refusals_say_why_never_500`, `test_already_here_says_what_it_matched`,
  `test_an_upload_not_the_profiles_or_a_file_not_in_it`, `test_a_double_tap_adds_once`, and the class `Adding`;
  the class `Deleting` (`test_delete_removes_every_copy`, `test_undo_of_its_import_does_the_same`,
  `test_another_import_s_document_isnt_deleted`, `test_listing_says_which_can_be_deleted`,
  `test_a_letter_typed_in_alone_is_deleted`, `test_a_bill_s_file_marked_a_key_document_isnt_deleted`,
  `test_a_bill_added_meanwhile_is_found_under_the_lock`, `test_a_record_of_another_import_linking_it`,
  `test_a_typed_document_naming_an_adds_file_is_its_own`, `test_roles_and_strangers`);
  `tests/test_security_refresh.py` `Reach.test_adding_and_deleting_documents_is_an_editors`.

### The documents' catalogue (#1401)
- **Who:** editors and owners change a document's Details (`PUT /api/profiles/{pid}/documents/{doc}/details`,
  `need(..., "editor")` in the route, before the document is looked up): a viewer is refused (403), an account the
  profile isn't shared with finds no profile (404), no session 401. Hidden in the demo; not on the sharing port; CSRF
  by `main.guard` as every write. Everyone the profile is shared with reads the catalogue in the records ("doc" on each
  record holding a file, the profile's tags as "docTags").
- **What is checked** (`doccat.clean`, `doccat.change`, `server/routes_doccat.py`): the document must be one a record
  of this profile links to (`records.document_events`; another profile's, or none, is "There's no such document in
  this profile's records.", 404); only the keys sent change, a key sent as null or empty removes it (lead ruling F9:
  `model_dump(exclude_unset=True)`); Kind one of the list, a legal kind only and always with Kind "key"; From and Kept
  at at most 200 characters, whitespace folded; a note at most 2,000, its line breaks kept; control, format (direction
  marks and overrides, zero-width), private-use and unassigned characters removed from all three, which are only ever
  shown as text; at most 50 tags, each an id of this profile's tags (a tag deleted since is refused in words, never
  made again); at most 100 key documents however they're marked (the Kind or the drawer's mark), as a settings import
  or a restore takes. The request's own limits are twice these, so a person reads the cap in words. Title and Date are
  corrections of the document's first record (`edits.add`, checked as any correction, the record's time of day kept).
  All in one transaction: a refusal writes nothing, never a 500.
- **At rest:** each document's row of `doc_catalog`, its key and body sealed, found by a keyed hash of its first
  record's key (`doccat.key_hash`, from the pepper); tag names sealed.
- **Logged:** counts only (`documents` {"change": "details", "count": 1}), never a title, tag, From, note or Kept at;
  a Title or Date set in Details is also the `edit` line any correction writes.
- **Several at once** (`POST …/documents/bulk`): the reply's `missing` lists the ids sent that aren't (or are no longer)
  a listed document of this profile, another profile's the same as a made-up one, so it tells nothing of other profiles.
  Its reply's `undo` (a Mark filed's too) is signed for the profile (`doccat.change_undo`), checked before it's unpacked,
  and puts back only what is still as that change left it.
- **Export and restore** (`export.py`, `doccat.for_export`, `from_export`, `restore`): Export everything carries the
  rows (`data.json` `docCatalog`, each by its record's key, its tags by name) and the tags (`docTags`), as every editor's
  export carries the records. Loading one (`server.manage import`, or an editor's upload on the import page) is
  untrusted input: every entry is checked as Details checks a change (`doccat.clean`: Kind, legal kind, From, note,
  Kept at cleaned and capped), a key at most 4,000 characters, a tag name 1 to 60 characters, at most 50 a row, a colour
  0-11, and an export holding more than 100 key documents or 200 tags is refused whole in words before anything is
  kept; with the profile's own, past either cap is refused too and the import's transaction writes nothing. Tags are
  matched by name (made where missing); a row the profile has already is left as it is, so an export, an older one with
  `keyDocs` in its `settings.json` included, can add marks and rows but never change or remove one here.
  (documents 3b, #1766) The links between documents and records travel too (`docLinks`, `doccat.links_for_export`,
  `link_from_export`, `restore_links`): each checked as a reference (an event's key at most 4,000 characters, or a type
  of `doccat.REC_TYPES` and a positive id), at most 20,000 an export and within a document's 200 and a profile's
  20,000 with the profile's own; restore puts a link to a record Sanguity keeps itself only on the row the same load
  wrote for the export's id (or the row found here for it), so it can never name another profile's row, and a link
  whose record the export doesn't bring is dropped and counted, never written.
- **Share links** carry none of it: a link's view (`share_links._build`) names its fields, never "doc", "docTags" or
  "keyDoc", nor a document's link.
- **Key documents:** the drawer's mark and unmark (`PUT`/`DELETE …/keydocs`, `server/routes_keydocs.py`) write the
  same row Details' Kind does: for a record holding a file, the row of the file's first record (`doccat.first_event`),
  so a mark made through any record holding it is the document's, on every one of them (`doccat.annotate` gives a
  record holding a file its `keyDoc` from that row only), and Details' Kind takes it off again.
- **The tag writes** (`…/doc-tags`, `POST`, `PUT`, `DELETE`, `POST …/doc-tags/{tid}/restore`; editors and owners,
  `need(..., "editor")` before anything is read; reading the list a viewer's): a name is folded as From is and 1 to 60
  characters, unique on the profile ignoring case; a colour an integer 0-11 (`StrictInt`, so `true` or `"3"` is a
  422); at most 200 tags a profile; a tag id the profile doesn't hold, another profile's included, is "That tag isn't
  one of this profile's." (404, never its name). Delete takes it off every row holding it, its rows' Filed kept, and
  its reply is the undo (`{"id", "name", "colour", "docs", "sig"}`). Restore takes the undo back from the page as untrusted
  input: its id must be the address's and one AUTOINCREMENT has already handed out (`sqlite_sequence`; a made-up larger
  one would move the sequence to its end, so no profile could make a tag again: 404), the tag is made with that id only
  when no tag holds it and no tag of this profile has its name: an id another profile's tag holds answers as one never
  handed out (404, whatever the name sent), else 409 "A tag named … was made since, so this one can't come back."
  naming this profile's tag that took the name, or else the undo's own name; it goes back only on the undo's rows still
  this profile's, at most 50 a row. Each write is one transaction, logged as a count (`documents` {"change": "tag",
  "count": 1}), never a name.
- **The undo squat, fixed (#1880).** An editor of profile A who learned the id of a tag profile B deleted could once
  restore it into A before B's Undo did. The undo is now signed: `sig` is a pepper MAC (its own label) over the profile,
  the tag's id, name and colour and its rows, checked with `hmac.compare_digest` on restore, and the tag goes back only
  on the signed rows. Any other undo is refused (400, "That Undo isn't the one this tag's deletion gave, so nothing was
  changed."), rolled back with the transaction. A used undo can be sent again after a later delete; it can do only what
  an editor of that profile can do by hand.
- **Downloading several as one zip** (`GET …/doc-zip?docs=`, a viewer's, as a document's own download): at most 200
  documents (400 past it, in words); every id must be a document this profile's records list
  (`records.document_list`), else 404 naming none, so it tells nothing of other profiles; each file's row and its file
  on disk are checked before the first byte is sent (a file gone: 404), since once the zip starts its status is said.
  Names in the zip are built on the server only (`doccat.zip_names`: `documents.file_name` of the title and day the
  page shows and the stored extension, a name met again numbered " (2)"), never from the request, so none has a
  folder, "..", or a control character. The zip is streamed (`doccat.zip_stream`): each file decrypted a chunk at a
  time and handed on as read, never whole in memory and never on disk; already compressed types (`export.STORED`) are
  stored, the rest deflated. Each file is logged as opened (`main._opened`, once a session), as its own download is.
- **Review:** met (4.2.1, 5.1.3, 7.1.2, 13.2.1).
- **Tests:** `tests/test_doc_catalog.py` the class `DetailsRoute` (`test_roles`, `test_what_isnt_sent_is_kept`,
  `test_title_and_date_are_corrections`, `test_a_change_files_it`, `test_one_file_two_records_one_catalogue`,
  `test_a_gone_tag_is_refused`, `test_text_is_cleaned_and_capped`, `test_logged_as_a_count`,
  `test_another_profiles_document_is_404`, `test_a_key_document_counts_toward_the_cap`); the class `ExportRestore`
  (`test_round_trip_into_a_new_profile`, `test_tags_are_matched_by_name_and_a_row_here_is_kept`,
  `test_an_old_export_with_keydocs_in_settings`, `test_a_damaged_part_is_refused_whole`,
  `test_too_many_key_documents_or_tags_are_refused_in_words`, `test_share_links_carry_none`);
  `tests/test_security_refresh.py` `Reach.test_a_documents_details_are_an_editors`. Key documents:
  `DetailsRoute.test_a_key_mark_is_the_documents`, `test_a_marks_move_from_a_second_record_lands_on_the_first`;
  `Catalog.test_one_file_two_records_the_first_records`. The tag writes: the class `Tags`
  (`test_make_rename_recolour`, `test_delete_takes_it_off_every_document_and_undo_puts_it_back`,
  `test_restore_skips_a_gone_row_and_another_profiles`, `test_restore_after_the_name_was_taken`,
  `test_the_name_is_sealed`, `test_roles_and_other_profiles`, `test_a_restore_never_names_an_id_never_handed_out`,
  `test_at_most_200`); the undo squat has no test yet (its follow-up adds one). The zip: the class `Zip`
  (`test_two_named_and_numbered` and `test_zip_names_are_the_servers` for names and stored or deflated types,
  `test_zip_names_numbered`, `test_each_is_logged_opened_once`, `test_streamed_a_piece_at_a_time`, `test_refusals`,
  `test_a_missing_file`).
- **Linked records (#1766).** Editors and owners link a document to a record (`POST …/documents/{doc}/links`,
  `{rec: {type, id}}`) and unlink it (`DELETE …/documents/{doc}/links/{rec_hash}`), `need(..., "editor")` in each route
  before anything is read: a viewer 403, an account the profile isn't shared with 404, no session 401; hidden in the
  demo, not on the sharing port, CSRF by `main.guard`. Everyone the profile is shared with reads the links in
  `GET …/documents` (each document's `links`); they're never in the served records or a share link. The document must
  be this profile's (`doccat.first_event`) and the record too (`doccat.ref_of`: an event by its id, a bill, plan year,
  follow-up, records request, own medication or journal entry by a row `WHERE id=? AND profile_id=?`); another
  profile's, admins' included, is 404 in words, the same as a made-up one, so nothing says whether it exists. What
  isn't a record is 400 in words; a link there already 409. The URL names a record only by `rec_hash`, a keyed hash
  (pepper) of its reference, never a title or a key; one that isn't 32 hex, or isn't one of this document's links, is
  404. The links Sanguity made (the records holding the file, results read from it, a typed bill's file) are worked out
  with the records, never stored and never taken from the request: Unlink rebuilds the reference from the record the
  listing names (`routes_doccat._made`) and checks its hash before hiding it with an `unlinked` row; a person's row is
  `linked`. Rows' bodies (`{doc, rec}`) are sealed; `doc_hash`, `rec_hash` and `state` plain. At most 200 rows a
  document and 20,000 a profile, refused in words. Logged as counts (`documents` {"change": "link" | "unlink",
  "count": 1, "import"?: true}), never a title, key or reference. **Tests:** `tests/test_doc_links.py` the class
  `Routes` (`test_roles`, `test_foreign_ids_are_404`, `test_bad_references_in_words`, `test_undo_both_ways`,
  `test_made_is_the_servers`, `test_already_linked_is_409`, `test_viewer_sees_links`); the class `Rows`;
  `tests/test_security_refresh.py` `Reach.test_linking_a_document_is_an_editors`.

### Document rules and suggestions (#1402)
- **Who:** everyone the profile is shared with reads its rules (`GET /api/profiles/{pid}/doc-rules`, `need(...,
  "viewer")`); editors and owners make, change, move and delete them, apply one and undo an Apply (`POST`, `PUT`,
  `DELETE …/doc-rules/{rid}`, `POST …/{rid}/apply`, `POST …/{rid}/undo`, `need(..., "editor")` in each route before a
  rule is looked up): a viewer is refused (403), an account the profile isn't shared with, an admin's included, finds
  no profile (404), no session 401. The writes are hidden in the demo (`route_policy.HIDDEN`), the list allowed; none
  is on the sharing port; CSRF by `main.guard` as every write. A rule id that isn't one of this profile's, another
  profile's or one SQLite can't hold, is "That rule isn't one of this profile's." (404), the same for each, so nothing
  says whether it exists. Reading the rules reads only `doc_rules` and `doc_tags`, never the records.
- **What is checked** (`docrules.check`, `server/routes_docrules.py`): what it looks for is any of its words, all of
  them or a phrase; where, the text, the file name (the document's listed title) or either; its words folded as From
  is (control, format, private-use and unassigned characters taken out), at least one and at most 200 characters and 20
  words (a phrase may be longer within 200); its tags ids of this profile's tags (`StrictInt`, so `true` or `"3"` is a
  422), at most 20; its Kind one of the list but never "Key document" (a key document needs its legal kind and is set
  one document at a time); From at most 200 characters, folded; On a yes or no (`StrictBool`); and something to do
  (a tag, a Kind or a From). At most 100 rules a profile. The request's own limits are twice these, so a person reads
  the cap in words. Each write is one transaction: a refusal writes nothing, never a 500. What a rule may set is only
  filing: tags, Kind and From. It never changes Filed, a key document's Kind or legal kind, or a field a person set
  (`docrules.run`): a value a person set, or changed since a rule set it, and a tag a person took off stay theirs;
  the first rule in order holds a field.
- **Matching:** no rule's words are ever a pattern. A document's name and text are made into words once (one fixed
  character class, `[^\W_]+`, casefolded), and each rule is set lookups of its words, or its phrase, its words joined, as
  a substring of the document's words joined: linear in the text, whatever a rule says. The text is at most
  `ocr.MAX_CHARS` (200,000 characters) a document; `Matching.test_ten_megabytes_against_a_hundred_rules` runs 100
  rules on 10 MB within 2 seconds.
- **The background run** (`docrules.step`, on the OCR thread after `doc_sha.step`): each document as it's added, and
  again once its text is read (`documents.rules_run`: 0, 1, 2), at most 20 a turn; the documents of a profile without
  rules are marked done in one statement, without decrypting anything (but those added on Documents, for their
  suggestions). Each document's text is decrypted as it's run (`docrules._text`), one at a time, never a batch's
  together. When a batch fails, each of its documents is run alone and one that fails alone is marked done, so a
  broken document never runs again and never costs the others their run.
- **At rest:** a rule's body (`doc_rules.body`) sealed (`atrest.FIELDS`); what a rule set on a document (`ruled`) and
  a document's suggestions (`suggest`) inside its catalogue row's sealed body; `position` and `rules_run` plain
  integers.
- **Logged:** counts only (`documents` {"change": "rule", "count": 1}, and an Apply's or an Undo's {"change": "rule",
  "count": n, "apply" | "undo": true} when it changed something), never a rule's words, a tag, a Kind, From or a
  title; a dry Apply and the background run aren't logged as activity. The thread's errors are logged as
  `log.exception("document rules")`, where it happened and never the message (`main.QuietTracebacks`), so no
  document's words reach the log.
- **Apply and Undo:** Apply runs the one rule (on or off) on every document the records list, keeping what a person
  set and what an earlier rule holds as the background run does; `{dry: true}` says what it would change and writes
  nothing, and with `titles: true` also gives the titles of the first ten documents it would change (to editors and
  owners, who read them already; not logged), which the question lists before it's confirmed. It reads one document's text at a time (`docrules._text`), never a profile's every one, and does all its
  reading before it takes the write lock (`docrules.matching`), so other writers wait only for its writes; a rule
  changed in between is matched again. Its reply's Undo is three small fields, `{rule, apply, sig}`:
  `apply` a random stamp each row it changed records with the value before; `sig` a pepper MAC under its own label
  (`docrules.UNDO_LABEL`) over the profile, the rule and the stamp, checked with `hmac.compare_digest`. Any other undo,
  another profile's or rule's, a changed stamp or a made-up one, is refused (400, "That Undo isn't the one this rule's
  Apply gave, so nothing was changed."), writing nothing. What's put back comes from the rows, never the request (the
  request is at most ten short fields): only a row still as the rule left it is put back (a row the Apply made
  deleted when nothing else is in it); one a person changed since is left whole and counted kept. A used Undo sent
  again finds nothing to put back.
- **Suggestions** (`docsuggest`): a date in the text (a real day from 1900 to today, never one right after "birth",
  "dob" or "born"), a name the records already hold, and the text's first line that reads as a title (at most 80
  characters, folded); nothing else of a document is read. The profile's name is read for one thing: a line that is only
  that name, or only a label for it, is never the title (`docsuggest._only_person`; fixed patterns over a line of at
  most 80 characters, none made from the name). Only for a document added on Documents, still in the Inbox,
  whose text was found; kept in its row and served only for an Inbox row. They never act alone: Use these is a
  person's Details save (it files the document and is logged as any), Not these (`{"suggest": false}`, editors only)
  only stops the offer, neither filing nor logged.
- **Export and restore** (`docrules.for_export`, `from_export`, `restore`; `doccat.for_export`, `from_export`): Export
  everything carries the rules (`docRules`: what each looks for and does, its tags by name), and in each catalogue row
  what rules set (`ruled`, a rule by its place in `docRules`, tags by name) and its suggestions (`suggest`). Loading one
  is untrusted input: each rule is checked as a person's (`docrules.check`), each row's `ruled` and `suggest` as their
  own shapes (a Kind of the list but "key", From at most 200, a place 0 to 100, a date an ISO day, a title at most 80);
  more than 100 rules, an export's or with the profile's own, or a damaged one, is refused whole in words before
  anything is kept. A place names only a rule the same load wrote or found here (else none), so an export can never
  name another profile's rule or plant an Apply's stamp; a rule like one here is left as it is.
- **Share links** carry none of it: a link's view names its fields, never "doc", "docRules", a rule's words or a
  suggestion.
- **Review:** met (4.1.3, 4.2.1, 5.1.3, 7.1.2, 8.3.4). No finding.
- **Tests:** `tests/test_doc_rules.py` the class `Routes` (`test_make_list_change_move_delete`, `test_roles`,
  `test_the_caps`, `test_logged_as_counts`, `test_reading_the_rules_never_puts_the_records_together`,
  `test_a_rule_write_moves_the_records_revision`, `test_sealed_at_rest`); `Checking` (`test_refusals_in_words`,
  `test_a_phrase_may_be_long_but_not_any_or_all`); `Matching` (`test_ten_megabytes_against_a_hundred_rules`);
  `Running` (`test_a_persons_change_survives_the_rule_running_again`, `test_a_filed_documents_own_fields_are_its_persons`,
  `test_rules_never_file_and_never_touch_a_key_document`, `test_the_first_rule_wins`); `Runs`
  (`test_a_failing_batch_is_marked_done`, `test_a_profile_without_rules_is_marked_at_once`); `Suggestions`
  (`test_no_suggestion_is_used_without_use_these`, `test_not_these_neither_files_nor_logs`,
  `test_a_portals_document_gets_none`, `test_a_filed_one_gets_none`, `test_viewer_cannot_use_them`); `Suggesting`
  (`test_only_filing_never_what_it_says`); `Logs` (`test_no_document_text_in_the_log`); `Applying`
  (`test_dry_counts_and_writes_nothing`, `test_a_forged_undo`, `test_undo_keeps_what_changed_since`,
  `test_roles_and_an_off_rule`, `test_the_undo_is_small`, `test_each_documents_text_is_read_alone`); `Exported`
  (`test_the_round_trip`, `test_a_rule_gone_is_place_0`, `test_damaged_or_too_many_refused_whole`);
  `tests/test_doc_catalog.py` `ExportRestore.test_share_links_carry_none`; `tests/test_security_refresh.py`
  `Reach.test_document_rules_an_editors_and_read_by_a_viewer`; `tests/test_demo_mode.py` (the routes' demo policy).

### Saved views of Documents (#1402, documents 5)
- **Who:** anyone the profile is shared with saves their own (`PUT /api/profiles/{pid}/doc-views`, `need(..., "viewer")`);
  an account the profile isn't shared with, an admin's included, finds no profile (404), no session 401; CSRF by
  `main.guard`; read-only in the demo (`route_policy.READ_ONLY`: every visitor is one account). Another account on the
  profile never reads, counts or learns of them: `GET …/settings` gives each account its own (`settings.of_profile`,
  by the account and the profile's uid), the settings routes refuse the key (404), `GET /api/settings/user` leaves it
  out (it would name other profiles' uids), and `settings.stored` never opens the row.
- **Stored and logged:** one user row, sealed; a view's names and filters are kept as health information. A change is
  the account's own event `settings.user` with the setting's label only: never in the profile's log, never a view's
  name, search or values.
- **Not carried:** share links (`share_links.build` reads only its own keys), Export everything (profile settings
  only), the diagnostic report, another profile's offline copy (not in `pwa.js` MINE). A backup restores the backup's,
  by profile uid.
- **Input** (`docviews.check`): at most 20 views a profile, names 1-60 characters and unique without case, a search
  of at most 200, filters only the tab's (Kinds of `documents.KINDS`, tag ids as whole numbers, years as whole numbers of at most 6 digits, From and
  source at most 200 characters, at most 50 of each), at most 3 pinned, 32,000 characters a profile; 64 KB a request
  at nginx. Nothing reads the records or a file; the Overview's card reads the tab's own list, only with a view pinned.
- **Tests:** `tests/test_doc_views.py` (`Views.test_a_saved_view_is_one_accounts_alone`,
  `test_another_profile_never_shows_it`, `test_a_profile_given_the_same_number_never_shows_it`,
  `test_the_settings_routes_never_change_it`, `test_share_links_and_export_carry_none`,
  `test_sealed_and_logged_as_the_accounts_own`); `tests/test_security_refresh.py`
  `Reach.test_saved_document_views_are_each_accounts_own`; `tests/test_demo_mode.py`
  `test_saved_document_views_are_refused`.

### Saves from an older page (#1563)
- A follow-up, a records request, a family history entry of one's own, a medication's schedule line, a medication of
  one's own or one's change to the records', an insurance plan, a bill and a medication's supply numbers (#1667) are
  listed with their version (`rev`), which the page sends back with a change (`was`); the change's transaction
  compares it with the row's as saved now, and
  refuses (409) one someone else saved since, a missing one included (`server/stale.py` `check`, `held`). A logged
  dose's correction and a journal entry's change are refused the same, but not one that sends no version (`same`). The
  version is a hash of the row's stored, encrypted body with its changed time, never of the plain text, so it says
  nothing of what the row holds; every save encrypts afresh, so each save has its own.
- Tests: `tests/test_calendar.py` `test_a_save_from_an_older_page_is_refused_and_done_is_sent_alone`;
  `tests/test_insurance.py` `test_a_save_from_an_older_page_is_refused`; `tests/test_supply.py`
  `test_a_change_from_an_older_page_is_refused`; `tests/test_med_log.py`
  `test_a_correction_from_an_older_page_is_refused`.

### About this person (#194)
- Birth date, sex used for reference ranges and height history are three profile settings (`person.*`), sealed like
  every health setting; no new column. Read by anyone the profile is shared with (`GET …/person`, viewer); changed by
  owners and editors (`PUT …/person`, `POST …/person/heights`, `DELETE …/person/heights/{day}`), each change logged as
  which setting changed, never its value. In exports and backups with the other settings. A share link shows them
  only when its owner ticks "About this person", which is unticked by default; nothing else reaches them. The due
  date for a baby born early (#196, `person.dueDate`) is one more such setting, changed with the birth date by the same
  `PUT`, and not in share links. So are targets of the person's own for home readings (#234, `person.targets`),
  changed per measure by the same `PUT` (owners and editors); a visit summary or share link includes them only when its
  "Your targets for home readings" section is ticked, unticked by default. The growth charts' tables (`www/js/growth-lms.json`, #196) are published reference
  data with no one's health in them, fetched from the app's own files like a script.

### The visit summary PDF (#48, #213)
- Anyone who can view the profile; made in memory, never written to disk, `no-store`; every PDF logged without its
  questions, notes or results (a count of them, `"prep"`). Its questions and notes are the visit prep's as the person
  making it sees them: shared ones and their own "Only me" ones, never another's (`visitprep.print_rows`, #1668; see
  Visit prep). The old questions drafts (#219, A4) moved into visit prep at schema step 68, each private to its writer.
- Allergies and conditions (#1373, `server/problems.py`): printed as recorded, ticked by default. A condition the
  person leaves out is filtered in `build()` before the preview, the PDF and the log, and the log holds a count only.
  `leave_out` is bounded (200 names, 300 characters). No new route or column.
- The phone's and watch's measures, immunizations, ECGs and BMI (#225, `server/measures.py`) are sections of their own,
  offered only when the profile has some and unticked unless the person ticks them; the same for share links, built
  from named fields only (no samples, no raw summary). No new route or column.

### Share links (#47)
- **Token (3.2.2, 6.3.1, 3.1.1, 8.1.3):** 256 random bits (`security.new_token`), shown once; only its SHA-256 is
  stored. It sits after the `#` of `share.html#…`, which browsers never send, and the page posts it in the request
  body, so it's in no URL, server log or `Referer`. The security log never holds it.
- **Least privilege (4.1.3, 4.2.1):** only owners make, list and revoke links. A link shows only the sections, labs
  and dates chosen, built on the server from named fields; no documents, report text, settings or other profile, and
  no route that changes anything. It works only until it expires (at most 90 days) or is revoked, and only while its
  maker is still an owner with an active account, checked at every view; once they aren't, it is revoked for good, so
  it doesn't open again if they're made an owner again (#590).
- **Fails securely (4.1.5, 7.4.1):** a wrong, malformed, expired or revoked token, and a body that isn't JSON, all get
  the same bare 404.
- **Anti-automation (2.2.1, 8.1.4):** `security.Throttle` per address for wrong tokens and per link for every view; a
  working link opens whatever others' wrong tokens from its address (#203).
- **Sessions (3.4):** the view reads no cookie and sets none; nginx strips cookies before it.
- **Logging (7.1.1, 8.3.5):** every view is in the profile's activity, readable by its owners, with the viewer's
  address and never the token; refused tokens are a `share.refused` security event.
- **Pages (14.4.3):** `share.html` is served under the same CSP as the other pages, with no inline script.
- **What a link shows over time (4.1.3, #1695):** its scope is fixed when it's made. A link made since 0.3.7 carries a
  mark (`labsAs`, `share_links.create`) and picks its labs by the names they're charted under, so a test whose spelling
  Sanguity has learned since shows all of it; a link made before has none and is matched by the names its results
  were charted under then, so it keeps showing only what it showed, never more (`share_links._picked`). Since a test's
  results in a unit that can't be converted are a series of their own (#1648), a link shows exactly the series ticked,
  by name, and nothing on it says another exists (only the owner's list does, `share_links.other_units`); one made
  before brings each unit's, as it did. A time on the page has its offset from UTC, never the maker's time zone, whose
  name can tell their city (#1671). Tests: `tests/test_share_links.py` `PickedByTest`,
  `tests/test_lab_aliases_change.py` `test_settings_saved_under_a_learned_spelling_apply_to_its_test`,
  `test_a_link_made_since_picking_a_spelling_shows_its_test`.
- **The page (3.1.1, #1555, #1590):** `share.html` takes the token out of its address once read, so a printed page
  doesn't carry it; it registers no service worker, and removes one an earlier version registered in a browser
  Sanguity isn't otherwise used in. The browser's own history still holds the address first opened (3.1.1).

### Phone and watch uploads per profile (#46, #148, #166)
- Each profile's own secret, made or replaced by its owners and editors on the Sources page, shown once and then
  only as its last four characters; kept sealed in the settings table and in the receiver's sealed secrets file.
  Health Connect signs each upload with it; Health Auto Export sends it as a bearer token (A1). Every profile's
  secret is compared in constant time; an upload lands only in the profile whose secret matched.
- A secrets file the receiver can't read (damaged, sealed with a key it lacks, not an object, not a file) fails closed
  (#1712): the secrets read from it last stay in force, and with none read yet every upload is refused, never the
  install's retired shared secret (`auth/watch_secret`, slot "") in their place, which is taken only while there's no
  secrets file at all; the log says why by the error's type alone (`receiver._unreadable`,
  `tests/test_receiver_hae.py` `test_an_unreadable_secrets_file_refuses_the_retired_shared_secret`).
- The receiver (`watch/receiver.py`, A10 for what it reads before a signature is checked): at most 4 uploads with a
  right secret read and parsed at once, 2 of them one profile's (`SLOT_READS`), more answered 503, a bearer one's body
  paced as an unchecked one's; an upload waiting to be folded in is queued as where it's archived, never its body
  (#1482). An upload a profile already has (the same bytes, the newest 10,000 a profile), sent again by the phone or
  replayed by someone who captured it, is answered `ok` and not archived or queued again (#1481). A deleted reading's
  id is matched as it is, never as a pattern (#1483); a record at a time past the calendar's end is left out alone
  (#1486); an upload that fails part-way leaves nothing (#1577). A profile's database that can't be read is set aside
  beside it as it was, still sealed, and built again from its archived uploads, the other profiles untouched (#596);
  its status file (`receiver-status.json`, slots and times only) is sealed with the app's key too (#1619), as is the
  note beside each summary of when its last upload came (`received.json`, a time only; set by an upload alone, the
  app reads it size-capped and checked, #1914). Tests:
  `tests/test_receiver_hae.py` `test_one_profiles_slow_uploads_dont_refuse_another_profiles`,
  `test_the_same_upload_sent_again_is_archived_once`, `test_sealed_and_an_old_plain_one_is_read_then_replaced_sealed`;
  `tests/test_receiver_poison.py` `test_a_deletions_uuid_is_matched_as_it_is_never_as_a_pattern`,
  `test_a_watch_db_of_zeros_is_set_aside_sealed`, `test_an_upload_that_fails_part_way_leaves_nothing`.

### Menstrual cycle tracking, opt-in (#183)
- Off for every profile until one of its owners turns it on (`PUT /api/profiles/{pid}/cycle`, owners only; reading it
  is owners' and editors', viewers get 403 and their page never asks). While off, the receiver takes every cycle
  record out of an upload before archiving it (`cycle.keep`), so none reaches `raw/`, its database or any summary;
  sexual activity is taken out of every upload, on or off, and never kept. A secrets file it can't read counts as
  off for keeping and deletes nothing (`receiver.cycle_state`). At its first start after this change it rewrites
  the uploads it archived before without them, once.
- Kept, they're in the receiver's sealed database and a sealed `cycle.json` apart from `daily.json`, so nothing that
  reads the watch summary (share links, the export's `watch/daily.json`, the visit summary) carries them by accident.
  `sanguity.db` holds only the sealed setting, never a record; the offline copy (#56) and `localStorage` never hold
  them. Never in a share link; in Export everything (`?cycle=1`) and the visit summary only when ticked each time, and
  the activity log says so (never a record).
- Delete all cycle data and turning it off hide them at once and ask the receiver, through the secrets file, to empty
  its table (then `VACUUM`, so no free page keeps them) and rewrite every archived upload without them; `cycle.json`
  says which deletion was done. An uploaded Apple Health export's cycle records are read only while tracking is on
  (#223), kept sealed as the import's own in `watch/cycle/<import id>.json`, never in a summary, and deleted with the
  rest at once by the app, waiting previews included; the export itself is written again without them then, streamed
  (`cycle_tracking.strip_uploads`, #555), and one uploaded while tracking is off is kept without them, as the receiver
  keeps a phone's upload, sexual activity never; one an older version kept as it came, or a backup made by one brings
  back, is written so once at start-up (`cycle_tracking.strip_old`). Any `.xml` with `<HealthData` in its head is taken,
  whatever it's called (#1205), and Export everything hands one out without its cycle records unless they're ticked
  in. The app's own part of a deletion is noted owed, sealed, in the transaction that asks for it, and taken off only
  once every upload is written again: a stop part-way or a rewrite that fails leaves the deletion not done, said on
  the card, and each start does it again; an upload whose rewrite fails isn't kept. What can't be reached is said on
  the card: backups made before (they can't be rewritten), files already downloaded, and the phone. Tests:
  `tests/test_cycle.py`.

### Offline records and installing the app (#56)
- The service worker keeps only the app's own pages, styles, scripts and icons, never `/api/`, documents or the
  connected-source return page. Offline records are a separate, opt-in copy (A5).

### The Sources, Sharing and Admin pages, and the first-run guide (#166, #168, #167, #175, #199)
- Pages only: they hold no data and show what the API lets the person see, by role. Settings → Install's sections (the Admin page's before #991) are
  each behind the `admin` dependency. The guide's state is a per-person setting ("", "skipped", "done") in plain
  text; it names no record.
- One Settings page (#991): this person's settings, the person's own (sign-in and security, this device, display) and,
  for admins, Install (what the Admin page had). Install's scripts are on the page for everyone, so what keeps the
  install's to its admins is the server: every route they ask for is an admin's, but the person's own sign-in and what
  any account may read (`tests/test_security_refresh.py`), and someone who isn't an admin isn't shown Install's groups.
  `account.html` and `admin.html` hold nothing but a link, and open their part of Settings.

### Backups in Admin (#200)
- Admins only, with their second factor; turning the schedule off or keeping fewer needs a fresh check. A check is
  by backup name, never a path, and restores into a temporary folder that's deleted; nothing downloads or restores a
  backup over the live data (that stays a command-line step with the app stopped). `backup_runs` holds file names,
  sizes, states and counts only. Every backup, failure, check and schedule change is an account event.
- The phone and watch data (#227) goes in as the receiver sealed it, never decrypted on the way; a check opens each
  database in memory only. Cycle records (#183) are compared but never named on the page or in a check's result: only a
  profile's owners and editors may know they're kept. A restore writes the receiver's data to its `keys/restore/`,
  which the receiver takes at start, keeping what it had aside; nothing in the API reaches either.
- A restore brings back records only (#917): accounts, passwords, passkeys, two-factor sign-in, linked sign-in
  identities and the sign-in provider (#1109), memberships, share
  links, calendar feeds, phone upload secrets and connected sources' sign-ins (the vendors' client secrets and each
  connection's tokens) stay as they are, from the database it replaces, so access ended
  after the backup stays ended; everyone is signed out. With no database to replace (disaster recovery), a damaged
  one (#958), or another install's, they're the backup's, and the restore says so and what to check. The phone data is
  staged only once the restore will go ahead.
- What a restore replaced (#595), `DATA_DIR/before-restore-<time>/`, is listed by name and time only, deleted 30 days
  after the restore (at start and hourly), or by **Delete now**: by name only, matching the names a restore gives, never
  a link or a path, with the fresh check; each deletion an account event (`backup.replaced`). No backup includes it.
  The phone and watch data a restore leaves in `DATA_DIR/watch-restored-<time>/` to be moved in by hand (#603) is
  listed and deleted the same way.
- A restore (the command line only, with the app stopped) refuses a backup this install's key can't open before
  anything is replaced, trying it on a sealed file or, with none, the backup's pepper in a temporary folder it removes
  (`backup._check_key`, #1215); moves today's files aside and puts the backup's in as one guarded step, undone whole on
  a failure (#1055), with nothing staged for the receiver until it will go ahead and nothing left by a stop just before
  it (#1089); keeps the activity log's entries made since the backup, each with who did it, so a removed viewer or a
  revoked link keeps its record; and logs itself in Install activity (#1522). Tests: `tests/test_backups.py`
  `test_13d_a_restore_with_the_wrong_key_refuses_before_replacing_anything`, `test_21_a_restore_that_fails_part_way`,
  `test_21d_a_stop_just_before_the_guarded_step`, `test_13g_a_restore_keeps_todays_activity_and_logs_itself`.

### One-click update, the app side (#1598)
- Two sides, two jobs: the app decides who may ask, the optional updater (a separate container) decides what runs, and
  each checks what it acts on itself. There is no network, token or shared secret between them: the channel is the
  mailbox folder `DATA_DIR/updater` (protocol 1), and the trust is the filesystem's. Only the app and the updater mount
  it. The app uses it only when it's a real folder (`lstat`, not a link), owned by the app's user, with no group or other
  write bit; otherwise it reads and writes nothing there, and says why (`server/updater.py`).
- The updater runs the install's compose file and `.env` as root-level Docker commands, so they must be files Sanguity
  can't change. The updater reads the app's mounts and is not ready, saying so, when the install's folder (the compose
  file, the `.env`) is the data, backup or watch folder, holds one as its own, or is inside one (`updater.holds`,
  `W_WRITABLE`); the README's one-click section says where the folder may not be. Tests:
  `Labels.test_an_install_folder_the_app_can_write_is_not_ready`.
- A run is recovered only while the updater is older than the run's target: the updater is updated last, after the run is
  marked done, so one already at the target version has an ended run, whatever record is put back for it. Test:
  `Watch.test_a_run_whose_target_the_updater_already_is_ended_and_is_not_recovered`.
- Setup opens the install's folders (the data, watch and backup folders, and the key folder on Unraid) by their own names
  only, and says so when one is a link; a file is made under a fresh name and renamed into place; the build scripts write
  in a folder of the container's own and their files are put into the build from there; a link or file where a folder
  belongs stops setup in words, and a link among the build's files is left as it is. Tests: `tests/test_first_run.py`
  `test_10` to `test_13`.
- Each file the app reads is opened `O_RDONLY | O_NOFOLLOW | O_NONBLOCK`, and `fstat` must say a regular file, owned by
  the app's user or root, at most 16 KB; it must be a JSON object with exactly its keys and types (a bool is never an
  int) and `protocol == 1`, or it's left unread (logged once per file and reason, never its content). Each file the app
  writes goes to a temp file made `O_EXCL | O_NOFOLLOW`, mode 0600, fsynced, then `os.replace`d over the name (a link
  planted there is replaced, never followed), and the folder fsynced. Tests: `Mailbox.*`.
- Admins only, with their own second factor, never on the sharing listener (no entry there: the bare 404), hidden in the
  demo (and `apply` refuses there too); Update now and Cancel also need a fresh check (`reauth_required`, audited with
  "update Sanguity" or "cancel an update") and pass the CSRF guard. The only input is `{"version"}` (40 characters at
  most, any other key refused), a confirmation that must equal the newer release the app's own check found: the run's
  id (a new UUID4), the version and both image digests (from the release the update check fetched over TLS) are the
  server's, so the caller chooses no version, image, digest, repository or command, nor an older version.
- What can't be forged: a status for another run is ignored (its id must name the open run); `done` while the old
  version still runs fails the run (the app compares its own version); text from the updater is cleaned and bounded
  before it's kept or shown (as text only); a cancel or a timeout racing the hand-over loses to one rename, the
  commit point (`backup.json` to `taken.json` by the runner, or to `withdrawn.json` by the app: only one wins). Tests:
  `Finish.test_status_for_another_run_is_ignored`, `Finish.test_done_on_the_wrong_version_fails`,
  `Finish.test_messages_are_cleaned`, `Cancel.test_too_late_once_taken`, `Timeouts.test_taken_is_not_a_timeout`,
  `Apply.test_refusals_write_no_request`, `Routes.*`.
- The page: what the updater says (`why_not`, `stage`, `message`) reaches it only cleaned (`clean`) and as text; `updating` tells any account only what a 503 already tells it; `update_ended` and its dismissal are admins' (the dismissal names the server's latest ended run, never one from the request). Tests: `Page.*`, `oneclick_notice_check`, `oneclick_run_check`.
- The freeze: from the backup before updating until the run ends, every write to the API on the app's own port waits
  (503 with Retry-After and code `updating`, route_policy's mode "updating"), but signing out and proving it's you (and
  Cancel) go on, and reads go on; share links on the sharing port go on too (its listener's mark wins, R3), what they
  log kept by a rollback; writes in flight are waited for (at most 10 minutes, then the run fails and the freeze lifts), and every
  background writer pauses where it writes (each thread classified, `updater.PAUSES`, `Pauses.*`). It's kept in meta,
  so a restart keeps it until the run ends; one left by a run that has ended is lifted at start. Two costs, accepted:
  an import queued after Update now and before the freeze (Update now refuses while one is queued or running) waits
  for the freeze, and if the update goes ahead the restart fails it as interrupted, its upload dropped, as any restart
  does (`jobs.recover`); and a dose reminder due during a freeze longer than notifications' 15-minute catch-up isn't
  sent.
- The backup before updating is an ordinary backup (origin `update`, by "updater"), named in the database before the
  copy, never pruned while its run is open, and checked before the updater is told it's there.
- `restore --rollback` (the command line, the app stopped) restores without the access merge only the backup whose own
  database names it as an open run's backup, and only one this install's key opens (`_check_key`), so it can't be
  crafted; and only while today's database, read only, still has that run under way, naming that backup
  (`backup._rollback_run`): every backup an update made names its run open in its own copy, so an old one, its update
  ended, is refused, as it is when today's database is none a restore can keep access from (missing, damaged, empty or
  another install's: judged as a plain restore judges it, `backup._judge_today`), whose words then name the way back,
  a restore without --rollback, as disaster recovery
  (`Rollback.test_without_a_database_of_today_the_way_back_is_a_plain_restore`,
  `test_each_database_a_plain_restore_takes_as_none_is_said_so`).
  Today's run may also have ended `stuck`, only as today's newest run and naming the same backup (updater 4, C1): a
  stuck run's words give this restore as the way back by hand, and an app started on the new version before it reads
  `stuck` and ends the run; an older stuck run, or one naming another backup, is refused
  (`Rollback.test_a_stuck_run_newest_today_is_gone_back_from`, `test_a_stuck_run_not_the_newest_is_refused`,
  `test_a_stuck_run_naming_another_backup_is_refused`).
  Anything else is refused before anything is moved (`Rollback.test_refuses_*`). Today's data is moved aside as for any restore; today's activity
  entries since are kept.
- (R2-3) A one-click rollback runs the release before's code on the newer version's database, so `meta.pepper`'s
  sealing must stay one the release before reads (`server/atrest.py` `load_pepper`); a new way of sealing it would make
  every automatic rollback refuse today's database as another install's
  (`Rollback.test_the_pepper_is_sealed_as_the_release_before_reads_it`, `Rollback.test_from_the_next_versions_database`).
- The way out of a run the runner took and never finished (its freeze would hold through restarts and restores):
  `python -m server.manage update --end` (`server/manage.py:984`), above in "Settings that change who can reach what".
- Fail closed once `backup.json` is handed over: while the app can't tell whether the runner may still take it (the
  folder missing, a link or otherwise not as setup makes it, a file there it won't read, or the rename refused; a folder
  moved away keeps the updater's mount), Cancel, the timeouts and a restart keep the run open and the freeze on
  (`server/updater.py:272` `_withdraw`). The run's stage and Cancel's refusal say it's the updater's folder
  (`DATA_DIR/updater`), what setup makes and the ways out; the install's log names the folder's path, what's wrong
  with it and how to put it right, once for each thing wrong, never what a file holds (`:665` `_cant_withdraw`). Once
  the folder is put right, Cancel, or the app's own next try, takes the backup back with no restart; `update --end`
  refuses until then, saying how (`FailClosed.*`,
  `Rollback.test_the_way_back_on_an_install_without_the_updaters_folder`).
- No secrets in logs: the app's log gets run ids, state names and versions only, never a file's content, the updater's
  why-not, a message, the project path or an environment line; activity details are sealed as every detail is;
  `update_runs` holds versions, states, the backup's name and cleaned messages only (plain, on purpose);
  `request.json` holds only public values (versions, image digests, a UUID and a time).

### Off-site copies (#156)
- **What leaves.** Only a copy sealed again under K_out (AES-256-GCM chunks, the header authenticated with each;
  `server/offsite.py:104-107`, `:153-171`) and, with escrow on, the key envelope under the phrase's scrypt key
  (`server/offsite.py:392`, `:407`; written at `server/offsite_jobs.py:932-940`). The object name shows only the
  backup's time (`server/offsite.py:62`, `:121-125`), bound to its manifest on opening
  (`server/offsite.py:135-148`). The test file holds fixed words (`server/offsite_s3.py:132`).
- **The storage is not trusted.** Its listing must be whole or nothing changes (`server/offsite_s3.py:780-795`,
  `:825`; `server/offsite_jobs.py:764-775`). A copy's SHA-256, chunks and manifest time are checked on every check
  and fetch, so a swapped or renamed copy is refused before it is used (`server/offsite_jobs.py:1448-1488`). Its words
  never reach a page, a log or the database: an error is the sentence for its code, from an allow-list
  (`server/offsite_s3.py:189-196`, `:254-267`), and a run's message one of the thread's own
  (`server/offsite_jobs.py:633-639`).
- **Deleting.** Only copies the table knows and a fresh listing shows, never after a failed upload, never while
  another install's envelope is younger than 7 days, never a locked copy or the newest checked one
  (`server/offsite_jobs.py:1200-1267`; `server/offsite.py:74`, `:507-511`). With "My storage does", never
  (`server/offsite_jobs.py:1216`).
- **Object lock.** Test connection passes where the storage refuses only the question whether the bucket has object lock (no
  such request, as Cloudflare R2, or a key that may not ask), and says it couldn't tell; a question that only failed still
  fails the test (`offsite_s3.Target.lock_known`, off-site 8). With days set, a copy or an envelope is sent only once the
  storage says the bucket has object lock (`offsite_jobs._locks`), so none is taken as locked where the lock was ignored.
- **Keys.** Older keys a copy needs are kept sealed (`offsite.keys`, `server/offsite.py:703-745`) and in the
  envelope; a key list that can't be read stops envelope writes and deletes, not sending
  (`server/offsite_jobs.py:849-855`, `:902-905`, `:1222-1225`).
- **Hosts.** With virtual-host addressing the host is the bucket's name before the endpoint's
  (`server/offsite_jobs.py:202-203`, `server/offsite_s3.py:410`), so each place a host is named (the outside contacts,
  `server/outside.py:67-78`, and the gateway's refusal, `server/outside.py:472-473`) includes the bucket's name, as DNS and
  TLS SNI already do. It holds no secret, and the bucket is named nowhere else (`tests/test_offsite_jobs.py`
  `test_with_virtual_host_addressing_the_bucket_is_named_only_in_the_host`).
- **Accepted.** An off-site run has no overall deadline: each socket wait is at most 60 s (`server/offsite_s3.py:118`,
  `:478`), so a storage that answers slowly but steadily can hold one off-site run. It holds up only other off-site
  runs; the thread's stop gives up after 5 s (`server/offsite_jobs.py:126-134`), and `recover` marks the run
  interrupted at the next start (`server/offsite_jobs.py:1791-1795`). Tests: `tests/test_offsite_s3.py`,
  `tests/test_offsite_jobs.py`.
- **The routes** (`server/routes_offsite.py`, off-site 4). Every one is an admin's (`Depends(admin)`, with the admin's
  own second factor), hidden in the demo and absent on the sharing port. Setting up or changing where copies go, both
  phrase routes, keeping fewer, bringing a copy back, deleting one and turning off need the fresh check, after the
  cheap refusals and before any change. A new place is saved only after a test of exactly those values passed within
  10 minutes (`offsite_jobs.tested`; one passed with "My storage does", which deletes nothing, saves only that), and
  a kept secret key is used only with the address, bucket, region and addressing it was kept for: another place
  needs it typed again (`offsite_jobs.sign_in_for`). The recovery phrase is in one answer only, `POST /api/offsite/phrase`, held in the server's memory for this session for 15 minutes;
  confirming it compares two typed words in constant time and never repeats them. A new phrase is written at the
  storage, read back and opened before it's kept, and only then are the old envelopes deleted, each once its lock
  has ended and only while Sanguity deletes old copies (one left still opens with the old phrase until it's gone).
  While turning off deletes every copy, nothing else is saved, changed or turned off (409). No answer, log line,
  activity detail, run row or outside contact holds the sign-in, the phrase, its bytes or the storage's own words
  (`tests/test_offsite_routes.py` `NoLeaks`); the page keeps the words in its dialog alone, never in a URL or the
  browser's storage (`tests/browser_check.py` `offsite_check`). Tests: `tests/test_offsite_routes.py`.
- **A WebDAV folder** (`server/offsite_webdav.py`, off-site 7). As with S3, only the host an admin typed is contacted,
  through `server/net.py`; a redirect is refused, never followed, and `http://` goes only to a local address, checked and
  then connected to (`server/offsite_webdav.py:428-446`).
  - The password is kept sealed, used only with the address and user name it was kept for (also after off-site copies were
    turned off), and never in an answer, an error or a log.
  - The server's XML is read only below 1 MiB and without a DOCTYPE or entity (`:131-158`); its words are never kept.
  - A PUT may be written in place as it arrives, so nothing is sent under its own name: each file goes up under a temporary
    one, its size is asked back, and it's renamed (`:580-677`). The key envelope is always written under a new number, never
    over a file (`Overwrite: F`), and read back before the one before it goes (`server/offsite_jobs.py:821-967`). What a stop
    left half sent is known as this install's by its first bytes, never by its name alone (`server/offsite_jobs.py:1079-1096`).
  - A list with a refused copy or envelope, without the folder's own entry, or with an undated copy or envelope is refused
    whole: nothing is marked, written or deleted, and the card says so while it lasts (`server/offsite_webdav.py:819-871`).
  - **Accepted:** WebDAV has no object lock, and an account that can rename files can usually delete them, so "My storage does"
    doesn't keep copies from someone who controls this server; a server's trash bin can still hold a deleted key envelope
    under an old phrase. `docs/off-site-copies.md`, A WebDAV folder, says both. The answer to an upload or a rename is
    waited for up to 10 minutes, a second at a time, so a stop isn't held up (`server/offsite_webdav.py:517-529`).
  Tests: `tests/test_offsite_webdav.py`.
- **Disaster recovery** (`server/offsite_recover.py`, `docker/setup.py:475`, off-site 5):
  - it runs in the setup service, with no database and no route; it never imports `outside`, `settings` or
    `offsite_jobs` (`tests/test_offsite_recover.py` `Command.test_isolated`);
  - secrets (secret key and recovery phrase) are read hidden when stdin is a TTY, never in argv, never printed
    (`tests/test_offsite_recover.py` `NoLeaks`);
  - only the typed host is contacted, through `server/net.py`, with TLS checked and `http://` only to a local address
    (`server/offsite_recover.py:71`, `:110-126`);
  - key envelopes are read at most 256 × 64 KiB (`server/offsite_recover.py:28`, `:135-163`), and the phrase is
    checked by key id before any decryption;
  - the copy is size-checked, GCM-authenticated, `verify()`ed and `check_name`d before it's placed, never over a file
    (`server/offsite_recover.py:328-367`, `server/offsite.py`);
  - the key file is written atomically, mode 600, never dropping a line: kept aside as `.before-recover` when there
    are no records, or appended when there are (`server/offsite_recover.py:267-294`);
  - **Accepted:** the contact isn't recorded under Outside connections (there's no database yet), and the host is
    printed instead. Tests: `tests/test_offsite_recover.py`.

### One-click update, the updater and its runner (#1598)
- Three containers from one image (`ghcr.io/sanguity/sanguity-updater`, `docker/updater.py`, the standard library
  only, no network module: `docker/updater.py:1-40`, `docker/updater.Dockerfile`), each with only what its job needs:
  - the `updater` service (`compose.release.yaml`'s `updater`, off unless `.env` sets `COMPOSE_PROFILES=updater`): the
    Docker socket and `DATA_DIR/updater` (the mailbox), nothing else; `network_mode: none`, no ports, a read-only root
    filesystem, root with every capability dropped but `CHOWN` and `DAC_OVERRIDE`, no new privileges. It writes the
    heartbeat, checks requests and starts a runner. `deploy/check.py:621-651` (`updater_service`) checks the service
    key for key against `deploy/check.py:68-85` (`UPDATER`);
  - a runner for each update (`docker/updater.py:828-844`, `start_runner`): the same socket and mailbox, and the
    install's folder at its own path (writable: the runner edits it); `--network none`, a read-only root filesystem,
    the same two capabilities. Its arguments are fixed (`Commands.test_the_runner_is_started_exactly`);
  - the check container (the file side of the ready check, every 10 minutes and on each request:
    `docker/updater.py:804-819`, `ready_files`; what it checks, `:760-788`, `check_files`; its arguments, `:791-801`,
    `check_main`): only the install's folder (writable, so it can tell whether the folder is), `--network none`, a
    read-only root filesystem, `DAC_OVERRIDE` only. It prints one line of JSON and writes nothing.
- Why root with `DAC_OVERRIDE` (owner question 2): the mailbox is the app's user's (0700) and its files are 0600, and
  the runner must read and write `.env` and the compose file whoever owns them, keeping their owner and mode. `FOWNER`
  isn't needed: each file is given its mode while it is still root's, then handed to its owner (`CHOWN`:
  `docker/updater.py:446-480`, `write`, `_put_file`; `:1224-1246`, `write_like`). The socket is root on this machine already, so
  these add no reach. Only `updater` mounts a `docker.sock`, only at `/var/run/docker.sock`; `compose.yaml` and
  CasaOS's mount none; web and receiver can't reach `DATA_DIR/updater` (`deploy/check.py:621-651`;
  `ComposeService.*`, `UpdaterService.test_each_gap_fails`).
- What it trusts, and what it checks before acting (tests in `tests/test_updater_container.py`):
  - the mailbox, by the app's own rules with the app's user (PUID) in its place: a folder of PUID's own that nobody
    else can write; each file opened without following a link, a regular file of PUID's or root's, at most 16 KB,
    exactly its keys and types; written through a temp file of its own, handed to PUID, then put in place
    (`docker/updater.py:308-332`, `folder_ok`; `:381-392`, `SHAPES`; `:399-443`, `read`; `:446-480`, `write`;
    `Mailbox.*`);
  - `request.json`, which anything writing as the app's user can write: an id is never taken twice, nor one over 10
    minutes old or a minute ahead; when Docker can't say whether a runner is at work, it waits for the next round and
    the heartbeat isn't ready; then a runner at work, a cool-down of 10 minutes after a run that didn't end done, the
    ready check run again and a version not newer than the running app's are refused with words
    (`docker/updater.py:1043-1089`, `take`; `:885-889`, `runners`; `:1099-1121`, `beat`; `Request.*`, `Heartbeat.*`).
    The request names only a version and two digests: never an image, a command, a mount, a path or a repository
    (`:381-392`, `SHAPES`);
  - the images: pulled by the digests the request names (from the release's notes, which the app fetched over TLS),
    tagged, then their `RepoDigests` and version label checked (`docker/updater.py:1946-1960`, `pull`); the new
    image's `update.json` must name this very release (`release` is `to`), allow one click from the version running
    and ask no steps by hand (`:1982-1993`, `policy`); its compose file is read through `docker create` and
    `docker cp`, never run (`:1962-1980`, `files_of`; `:1318-1332`, `_member`; `Prepare.*`). Any refusal ends the run
    `failed` before anything changes (`:1383-1427`, `prepare`);
  - the repository is `SANGUITY_IMAGE` from `.env`, an image name with no tag or digest, which the running app's image
    must be of (`docker/updater.py:637-641`, `repository`; `:677-693`, `app_version`); the install (project, folder,
    compose files, env file) is the compose labels on the updater's own container: absolute paths in the install's
    folder, with no `:`, `,` or control character, names of at most 60 characters, and the folder never `/` nor in the
    paths the runner's image uses (`:607-634`, `labels`; `:563-568`, `path_ok`; `:549-553`, `PATH_ODD`, `NAME_MOST`,
    `RESERVED`; `Labels.*`, `Files.*`);
  - the compose file: replaced only by the checked image's own, and only when it is the running release's as it was
    shipped; one edited by hand is left when the release doesn't change it, and refused when it does
    (`docker/updater.py:1155-1172`, `normalize`, `decide`; `:1422`, in `prepare`; `Compose.test_the_four_cases`). Just
    before the stop, after the wait for the backup, the files are checked, the decision made and the compose files
    read by compose again, so an edit made during the wait is never overwritten and an override or `.env` edited then
    is held to the same rules (`:1508-1524`, in `apply`;
    `Apply.test_a_compose_file_edited_while_waiting_is_never_overwritten`,
    `Apply.test_an_override_edited_while_waiting_is_checked_again`). Read with the new version written in, the compose
    files must bring Sanguity's two checked images and no other version of them, and every image they name must be on
    this machine, as `up` never pulls nor builds (`:1429-1464`, `candidate`; `:1553-1563`, `start`;
    `Compose.test_candidate_images`);
  - `.env`: only its `SANGUITY_VERSION` lines change (the version is three numbers, so nothing else can be written in);
    a copy is kept first (`.env.before-update-<the version before>`, as the compose file's); owner and mode kept; a link
    is refused, never followed (`docker/updater.py:1179-1195`, `env_edit`; `:1198-1221`, `read_plain`; `:1224-1246`,
    `write_like`; `:1249-1254`, `copy_before`; `:1662-1672`, `keep`, `put`; `Env.*`).
- The commit point: the runner takes the backup only by renaming `backup.json` to `taken.json`, reads `taken.json` back
  and uses only it, and applies only when no `cancel.json` names the run, before and after the rename
  (`docker/updater.py:1470-1499`, `wait_for_backup`, the rename at `:1483`; `Commit.*`).
- Every Docker call is a fixed list of words with no shell, a minimal environment (`PATH`, `HOME` and `DOCKER_CONFIG`,
  and the new version for reading the compose files) and a time limit (`docker/updater.py:503-520`, `env`, `docker`;
  `:80-81`, `TIMEOUT`; the runner's log followed at most 8 hours, `:72`, `RELAY_MOST`, and `:1002-1021`, `_follow`).
  Inspects ask only for the fields they need, never a container's environment (`:497-500`), and compose is asked only
  for its images and services (`:1444`, `:1454`, `:1778`, `:1786`, `:1848`), never the whole configuration, which would inline `.env`
  (`Commands.*`).
- The ticker: while a runner works, `status.json` is written every minute, through every command, so the app's
  silences (15 minutes, 30 once applying: `server/updater.py:873`, `:1058`) only mean a runner that's gone
  (`docker/updater.py:1272-1315`, `Status`, its `_tick` at `:1308-1315`; `:71`, `STATUS_EVERY`; `Ticker.*`). It writes
  through the rollback too, its restore and `up` included, so `update --end` never ends a rollback that's alive (R2-2,
  `Ticker.test_through_the_rollback`).
- Once Sanguity was stopped, any failure goes back (updater 4, design §5.5; `docker/updater.py:1813-1874`, `go_back`):
  Sanguity stopped (`:1770-1811`, `stop_services`: the active compose file's services but `updater` and `setup`
  stopped with `docker compose stop`, and running or restarting project containers absent from it stopped directly with
  `docker stop` only when their service belongs to the old or new compose file — the old file read from its
  `.before-update-<from>` copy when replaced; a copy it can't read doesn't stop the way back — never touching `updater`, `setup`, or unrelated containers sharing the
  project label); `.env` and the
  compose file put back from their copies when they may have been edited (`:1893-1906`, `put_back`: `read_plain`, then
  `write_like`, the same bytes, mode and owner; a missing copy is `stuck`, never guessed); once the new version may
  have started, the backup made just before restored with the old image (`restore --rollback`, the app's own guard
  above: the backup's database and today's must name the run); then the old compose files read, the version before
  started (`up --pull never --no-build`) and checked as the new one is (`:1572-1594`, `checks`: the version it says,
  the image ID recorded before the stop, `started.json`). It ends `rolled_back`, saying why and whether everyone was
  signed out (`GoBack.*`). Nothing runs over a restore that failed or ran past its 4 hours; the updater itself is never
  updated on a rollback.
- The runner's record, `DATA_DIR/updater/runner.json` (R1; `docker/updater.py:1133-1150`, `RECORD`, `RECORD_OWNER`,
  `OWN`; `:1351-1364`, `note`, `noted`): how far the run got (copied, edited, `up` started, going back, ended, the
  recoveries), with the versions, the backup and the two app image IDs, written before each step it records, so it
  never understates. The runner writes it as root and never hands it to PUID; it's read only while root's, a regular
  file of at most 16 KB with exactly its keys and types (`:399-443`, `read`). The app's user can delete it, not forge
  it; it can forge `status.json`, but recovery needs a root record naming the same run, not ended, so at most it goes
  back to the version that ran before that run, as a failed update does anyway (`Record.*`,
  `Recovery.test_needs_its_status_and_record`, `test_an_ended_record_is_never_recovered`). A record the updater or a
  recovery runner ends `stuck` is marked ended, so it's never recovered from after.
- Recovery mode (R9-R11): a run found applying or going back with no runner alive (a restart of the machine or of
  Docker) gets a runner in recovery mode (`docker/updater.py:908-981`, `settle`, `recover`; `:828-844`,
  `start_runner`, its name of its own and `--recover`). It finishes the run (`done`) only when the new version may have
  started and app, web and receiver are healthy and the checks pass (`:1678-1719`, `recover`; `:1735-1751`,
  `healthy`); before `up`, `rolled_back` alone only when the version before is healthy, checks out and the files are
  as before; else it goes back. At most 3 recovery runners for a run (`:77`, `RECOVERIES_MOST`): the updater, as root,
  counts each in the record before it starts it (none it can't count), and keeps its own count too; then `stuck`;
  without a usable record, the install's labels, a count written or a runner that starts, or with an app running an
  image that is neither the record's old nor its new one (Sanguity changed by hand since), `stuck` at once with the
  interrupted words (`Recovery.*`, `Watch.*`).
- `stuck` only when going back fails too (R7; `docker/updater.py:1916-1944`, `stuck`): Sanguity stopped first (not
  again when that stop was what failed), never retried; the way back by hand, as the run went (`:855-865`, `way_back`: it starts
  with `docker compose stop`; the files put back only when this run may have edited them, the compose file only when
  it replaced it; the restore only once the new version may have started; "Sanguity may still be running" unless the
  stop worked and the old compose file's copy, when there is one, could be read), is the same in the message, in `DATA_DIR/updater/WHAT-HAPPENED.txt` (handed to PUID, 0600; fixed words, versions, file names, the run id, a time
  and the backup's name, no path and nothing of `.env`; removed when the next run is claimed) and in the log
  (`:204-237`, the words; `Stuck.*`). An error of its own is said by its kind only, never a traceback (`:1639-1653`,
  in `go`; `:1864-1874`, in `go_back`; `:993-1000`, `_relay`; `:2009-2010`, in `watch`).
- The new app's last 20 log lines (owner question 4), read before the rollback's stop removes its container (once: not
  when a recovery runner goes back again): printed
  only to the runner's log (relayed by the updater), each line only when it's printable, at most 500 characters, with
  no `=` and no `@` and not like a setting; never put in a status, the database, the page or `WHAT-HAPPENED.txt`
  (`docker/updater.py:1876-1891`, `app_tail`; `:68`, `APP_LINE`; `Logs.test_the_app_tail_filter`). Those lines were in
  Docker's log store on the same host already.
- No secrets: `.env`'s content is never logged, relayed, put in a status or a heartbeat, nor passed in a command's
  environment; Docker's output is never printed or stored (`docker/updater.py:509-520`, `docker`; the one exception, the
  new app's filtered tail, above); the updater prints fixed words with versions, run ids, file names, states and exit
  codes only (`:242-270`, `:277-279`, `say`), and
  relays a runner's line only when it is the runner's own kind of line and not one that looks like a setting
  (`:67`, `RELAY`; `:879-882`, `relayed`; `Logs.*`). The app cleans the words again before it keeps or shows them
  (`server/updater.py:300`, `clean`, used at `:468` and `:961`).

### Sign in with OIDC (#1109)
- One provider per install (`server/oidc.py`, `routes_oidc.py`): the authorization code flow with PKCE (S256), `state`
  and `nonce` (each 256 random bits), kept in memory for 10 minutes against a random browser token set as an HttpOnly,
  SameSite=Strict cookie (over HTTPS `__Host-sanguity_oidc` at `/`, which a sibling name or plain HTTP can't plant; else
  `sanguity_oidc` at `/api/login/oidc`); a sign-in's start never refused (behind a reverse proxy
  every visitor shares one address), a full store (10,000) dropping the adding address's own oldest first (an IPv6
  one's /64); a link's or a fresh check's the account's own, at most 30 in 10 minutes and 20 waiting; a state is used up as it comes back, whatever follows, and refused
  from another browser. The redirect URI is the install's sign-in page at its public address, exactly.
- The ID token's signature is checked against the provider's JWKS with `cryptography`: RS256 (2048-bit keys at least)
  or ES256 only; `none`, HS* and any other alg refused, as is a header naming keys of its own (`jku`, `jwk`, `x5u`) or
  `crit`. Then `iss` (the discovery document's, which must name the issuer set up), `aud` (and `azp` where there are
  several audiences, or it's given), `exp`, `iat` (not in the future, at most 10 minutes old) and `nbf`, with 2
  minutes' skew, and the nonce (constant-time). The issuer must be https.
- An identity is found by (issuer, sub) in `oidc_identities` (schema 49; unique); none is made automatically. A sign-in
  ends in `main._start_session` as a password's: the lengths, the device cookie, `login.ok` in the security log. Its
  session passes the fresh check only while the ID token's `auth_time` is within `REAUTH_MINUTES` (none: never), and a
  passkey's tap after it keeps that time; one that verifies the person, or a code, is a fresh check of its own (#1187).
  A failure once the code reached the provider (or an identity linked to no account, or disabled) is `login.fail` (step
  `oidc`), counted by the throttle and the admins' failed sign-ins notice: a browser that has signed in here before on
  its own key, any other on its address's. A return refused before that (a state that matches nothing, or started in
  another browser, or the provider's own refusal) is neither counted nor kept: `login.refused`, logged only (#1187).
  Sign in with OIDC only goes on only for an admin with a code or a passkey, or once the provider's ID tokens carry
  `auth_time`, so a fresh check stays possible; while it's on and they don't, an admin's last code or passkey can't
  be removed either.
- The provider's second factor counts only where its ID token says so (`amr` saying `mfa` or naming RFC 8176 methods of
  two factors, knowledge, possession and inherence, or the admin's `acr`; methods of one factor, or `user`, `pop`,
  `rba`, `geo`, `mca` and `wia`, which say nothing of factors, are one), the provider's fresh check's `auth_time` no
  earlier than its start, for that session alone (`sessions.idp_mfa`); otherwise the account's own code or passkey follows,
  with the same ticket as after a password.
- Linking adds a way in: one's own with the password, as adding a passkey asks it, by signing in at the provider
  (`prompt=login`), finished only for the session that started it; an admin's for an account by its subject, after the
  fresh check, which the account is told on its Sign-in and security (and the security log, as its event) and whose
  name the provider gives shows once it's first used. Unlinking ends the
  account's other sessions (an admin's, all of them), and a sign-in with that identity still under way as it's unlinked
  starts none after it (`oidc.still_linked`, read in the session's transaction; a second step's ticket keeps the
  identity, #1727).
- The client secret is encrypted with the data key (meta `oidc.secret`, resealed by a key rotation) and never sent to a
  page; `OIDC_CLIENT_SECRET` in the environment wins. Each follows its issuer's origin, scheme, host and port (#1553):
  a saved one is removed when the issuer moves to another, to be typed again (logged, under the environment's too);
  the environment's goes only to the issuer it was first sent to (meta `oidc.secret_env`), as `OUTBOUND_PROXY_PASSWORD`
  goes only to the first proxy it was sent to (meta `outside.proxy_password_env`). The binding follows the origin, not
  the value: a changed value stays bound there, one that can't be read is sent nowhere (said once in the log), and only
  the server's command line, `python -m server.manage secrets-rebind`, clears both (said, and in Install activity), so
  each binds to the one in force at its next use. An admin's change of issuer or proxy binds the one in force first.
  Each change to the provider asks for the fresh check and is in the install's log (the secret by name only). Contact goes through the gateway to the issuer's host and the hosts its
  discovery names for the token endpoint and JWKS, none while no provider is set up, each listed under Outside
  connections for admins.
- Sign in with OIDC only refuses a password sign-in and a passkey on its own; it's refused until the admin's own
  identity has signed in with the provider as set up now, the provider can't be changed while it's on, and nobody can
  unlink their own last identity then. The password confirms nothing then (`/api/me/reauth` refuses it): where the
  password is asked (two-factor sign-in, passkeys, linking), a fresh check with a code, a passkey or the provider stands
  in (`sessions.stepped_at`, never a sign-in's), the provider's a round trip with `prompt=login` and `max_age=0` whose ID
  token's `auth_time` must be now, as an identity linked to that account; nobody is held at a password change.
  `server.manage oidc-only off` is the way back. Turning the provider off under it (or every outside connection, or
  blocking a host of the provider's, whatever its port or however its address is written, not an address its name resolves to, #1719, A15) is asked first, in
  the words of those rules: nobody can sign in, admins included, not with a password nor a passkey on its own; who's
  signed in stays so; and the command that puts it back is named (#1711), for a block the one that puts back the
  hosts blocked before (`outside._locks_out`, `tests/test_oidc.py`
  `test_blocking_the_providers_host_under_oidc_only_is_asked_first`).
- Managed by the environment (#1158), it fails closed (#1714): `OIDC_ONLY_FILE` naming a file that can't be read or is
  empty, or an `OIDC_ONLY` value it doesn't take, keeps OIDC only on; `OIDC_ISSUER_FILE` or `OIDC_CLIENT_ID_FILE` that
  can't be read or is empty keeps the value last read from it, and with none read yet, or an issuer or client ID that
  fails the page's check, the provider is off for signing in (never the page's value) (the sign-in page says
  so, naming the variable, never the path) while OIDC only still refuses passwords. The log names the file, never its
  contents (`config.managed_state`, `tests/test_oidc.py` `test_a_named_file_that_cant_be_read_never_lets_passwords_back_in`).
- Since 0.3.7: every session started while a provider is set up, and Log out, mark the browser (an HttpOnly cookie,
  `__Host-` over HTTPS) so its next sign-in at the provider sends `prompt=login`, for the session's length and 30 days
  more: on a shared browser the next person isn't signed in as the last (`routes_oidc.signed_out`, #1526, #1641). An
  identity linked at an earlier provider is listed, marked so, with Unlink, on the person's own card and an admin's
  (#1588, #1642). A failed discovery is answered from memory for 30 seconds, contacting nobody (#1551); a saved secret
  the keys can't open is treated as none (#1529). Tests: `tests/test_oidc.py`
  `test_after_log_out_the_next_sign_in_at_the_provider_asks_who_it_is`, `test_a_session_that_ends_any_way_leaves_its_browser_marked`,
  `test_an_admin_sees_and_unlinks_an_identity_linked_at_an_earlier_provider`, `test_a_failed_discovery_is_remembered_for_a_while`.

### The diagnostic report (#1118)
- **Input:** none but `?errors=0|1` on `GET /api/diagnostic` (`server/routes_diagnostic.py`); anything else is a 422.
  The report is built from `diagnostic.FIELDS` alone: bools, whole numbers, versions, days, sizes and words from fixed
  lists, each value passed through `diagnostic.check` before it leaves; the page's half (`www/js/report.js`, this
  browser) is made in the page from fixed lists, checked by `diagOk` the same way, and never sent to the server.
- **Who:** anyone signed in, past the password-change and second-factor gates. The install's part, and recent errors
  when asked, only for an admin with Install's access (`main.admin`, its refusal and audit line). Counts only for the
  profiles the person is on, an admin's too, each unnamed ("Profile A") and in a random order; a profile whose records
  can't be read is its role and `readable: no`.
- **Limits:** every install and restart setting is in `SETTINGS_IN` or `SETTINGS_OUT` with why, so a new one can't
  join unseen; event kinds, import formats and threads are fixed lists, an unknown one "other"; cycle records,
  condition presets, key labs, targets and ranges are never counted; whether a payments file's choice is remembered, per kind, is reported for profiles one owns or edits (never its names or words).
- **What's sent:** nothing. The page shows the whole report as one string, and Download and Copy use that string.
  **Open an issue on GitHub** is a link the person follows, carrying the version and the browser's family and system.
- **At rest:** nothing. Recent errors are `diagnostic.ERRORS`, the last 20 in memory, gone at restart: each its hour,
  route template or thread, exception class and `server/` frames, never a message, a line of code or a path. Making a
  report is an account event (`diagnostic`) holding only whether recent errors were asked.
- **Review:** met (4.1.3, 7.1.2, 8.3.3, 8.3.4). No finding.
- **Tests:** `tests/test_diagnostic.py` `test_nothing_identifying`, `test_the_rendered_text_too`,
  `test_errors_hold_no_canary`, `test_every_install_setting_is_classified`, `test_only_memberships_even_for_an_admin`,
  `test_errors_are_for_admins_alone`, `test_a_user_agent_never_reaches_it`,
  `test_a_logged_error_is_noted_without_its_message`, `test_frames_outside_server_are_library`.

### Household (#1669)
- **Input:** none (`GET /api/household`, `server/routes_household.py`): no profile id; `household.left` ids not the
  caller's are ignored. A dose logged from the page goes to the profile's own route with `seen`, at most 1,000 whole
  numbers (`routes_meds.Dose`): they're only compared with the profile's own doses, inside the transaction that saves,
  and a refusal (409) names the day, time, status and logger, and gives the ids, of up to three doses the log shows
  every member. `also` in the answer is the same: doses of the listed medications on no row, with who logged them.
- **Who:** anyone signed in past the password-change and second-factor gates; memberships read in the request
  (`main._profiles_for`), an admin's too (`is_admin` is never read). A digest is kept per profile in memory, keyed by
  the records' revision, and read only after the membership is.
- **Limits:** 30 profiles, 20 doses each, 3 appointments; one profile that can't be read is `error: true`, its error
  logged without its message; a count of what's new, or of what's waiting, that fails leaves only `news` or `look`
  null, logged the same way.
- **Waiting for you's count** (`look`, #1671): one number, for owners and editors alone, as `GET …/look/count` gives them;
  null for a viewer, who is refused that list.
- **What's sent:** nothing; no notification, share link, feed or export carries it.
- **At rest:** nothing but the two plain settings (profile ids, a boolean).
- **Review:** met (4.1.1, 4.1.3, 4.2.1, 7.1.2). No finding.
- **Tests:** `tests/test_household.py` `test_each_profile_one_is_on_with_its_role`, `test_access_ends_between_two_requests`,
  `test_left_off_and_stale_ids`, `test_a_viewer_cant_write_through_it`, `test_each_look_is_logged_once_a_session`,
  `test_what_waits_is_counted_for_owners_and_editors`.

### What's new since the last import (#1670)

- **Page** (`www/js/news.js`, whats-new 2): every word drawn as text (`el()`), never markup. The card is read from
  `GET …/news` once the records have loaded, never offline and never kept offline. It shows what the server sends this
  account and filters nothing. Done sends the account's own marker (`PUT …/news/seen`, no account named in it). A
  failed read shows no card and logs its status only. The demo's visitor has no marker, so the demo shows no card.
  Flags come only through ranges.js (`FLAG_OF`, `flaggedWords`), with the range note beside them; no word of the
  app's says what a result means (`tests/test_whats_new.py` `PageWords`, `news_card_check`).
- **Where an import is brought in** (whats-new 3): an import's card, a typed-in save's line and Import history's What it
  brought read `GET …/news/import/{iid}` (a viewer's read of one import of the profile; 404 for another profile's or one
  undone) and draw its words as text. The card and the save line ask only for an import that brought lab results;
  a failed read shows nothing and logs its status only. On Sources the rows are the server's words; share links load
  none of it (`tests/test_whats_new.py` `Pages`, `news_imports_check`).
- **Notification** (whats-new 4): every import saved calls `notify.imported` in its own transaction (`manage import`
  after its commit); a guard test (`tests/test_notify.py` `EveryImport`) finds every function that stores one. It
  makes the `results` notification for each person who turned New records on and can still see the profile
  (`wanting`), less whoever brought the import by What's new's own rule (`whats_new.brought`, pinned to
  `new_imports`), and none for the setup build's rebuild or an import of nothing; one per person and profile every
  10 minutes (`RESULTS_QUIET`). An import of menstrual cycle records alone is news to owners and editors only
  (`watch_store.shows`): a viewer's notification, card and count never tell of it
  (`test_cycle_records_alone_are_no_news_to_a_viewer`). Its words are still `message()`'s alone, "Sanguity: new
  records for Ben", and its request today's: checked, body and headers, for an upload, records typed in and the
  command line's import (`tests/test_notify.py`), and for a scheduled pull and Fetch anyway
  (`tests/test_connections.py`); for a document added, only who is told (`tests/test_documents_add.py`).
- **Household** (whats-new 4): `GET /api/household` carries, per profile the caller is a member of (read in the
  request), `whats_new.count` of the caller's own marker: two numbers, or null when nothing is new; it reads no
  records when nothing is new. The page draws them as text, with a link to the profile's Overview
  (`tests/test_household.py`, `household_news_check`).

### Public demo mode (#1176)
- **Input:** any request from the internet; no cookie is read (`main._session` calls `demo.visitor_session`).
- **Who:** the built-in `demo` account, a viewer of the demo profile only, checked on every request (three conditions in
  `demo.visitor_session`); `demo-owner` is disabled; no admin exists.
- **Routes:** deny by default; each `(method, path)` has one of four verdicts in `route_policy.DEMO`: **ALLOW** (a
  viewer's reads, and `POST /api/logout`, which does nothing), **PREVIEW** (renders that save nothing: the visit
  summary's preview, PDF and lab day, the emergency card's preview, PDF and image, the documents' text search),
  **READ_ONLY** (403 with `This is a read-only demo: nothing you change is saved.`, code `demo_read_only`: a write a
  viewer could make), **HIDDEN** (404 `Not found.`: admin, editor and owner routes, sign-in and setup, account
  security, outside contact). A route missing from the table is HIDDEN for GET and HEAD and READ_ONLY otherwise;
  `tests/test_demo_mode.py` fails until every route is listed. Pages: only `route_policy.DEMO_PAGES`.
- **Two walls:** the table, and `PRAGMA query_only=ON` on every request's connection (`main.get_db`); a write that
  reaches the database is answered READ_ONLY and logged as an error (`main.read_only_database`). The nightly reset and
  start-up write on their own connections, outside the request path.
- **Limits:** per address 600 API requests in 5 minutes and 6 PREVIEW renders a minute, and 2 renders at once
  server-wide (`demo_limits`), keyed by a salted hash (an IPv6 address by its /64, an IPv4-mapped one as IPv4); past
  a limit a 429 with Retry-After (it replaces a policy refusal), and a render that gets no slot in 5 seconds a 503. A
  refused or missing route counts toward the address's count, and so does any cross-site `/api/` request a visitor's
  browser makes. `GET /api/healthz` answers 204. So a hostile page a visitor opens can fire 600 requests (even plain
  `<img>` GETs) from that visitor's browser and lock the visitor out of the whole demo for 5 minutes; a preview request
  refused by the cross-site check also counts toward the render limit. It reveals nothing, comes with any per-address
  limit, and is accepted for a demo of fictional records. Two addresses whose renders were long could hold both render
  slots between them; renders on the fictional data take well under a second (the summary PDF with every section
  measured about 0.04 s, under 0.1 s, in a test client).
- **Body and time limits:** the plain port has no nginx in front in demo mode, so it carries built-in HTTPS's limits
  (`__main__.plain_server`: `https_guard.Limits` for the size of a body, `HeadInTime` for the time to send a head and
  a body, a cap on connections): a body past its route's size is refused 413 and one that doesn't all arrive reaches
  no route, so it holds no render slot. Outside demo mode nginx has them (`tests/test_demo_mode.py` `PlainPort`).
- **Forwarded addresses:** the limits count the address uvicorn reports, so demo mode refuses to start while
  `FORWARDED_ALLOW_IPS` trusts every address or real clients at large (`*`, a network of /3 or wider, alone or as
  networks that together make one, or one holding `::ffff:0:0/96`, every IPv4 client of a server bound to `::`), in the
  setting in force or in the environment (`demo.check_proxies`, in `main.lifespan` under `python -m server` and uvicorn
  alike, and first in `server_settings.start` before the environment is taken in, so a refused start records nothing and
  setting the address right clears it):
  with `*` any client could send a made-up `X-Forwarded-For` with each request and never reach a limit.
  `SANGUITY_DEPLOYMENT=release` (and every other template's kind) makes `*` the default, so a demo copying it must set
  `FORWARDED_ALLOW_IPS` to the proxy's own address. The sketch in `docs/demo-mode.md` publishes the plain port on `127.0.0.1` only, so
  outside clients can't arrive from the trusted gateway address. uvicorn's own `--forwarded-allow-ips` flag isn't seen
  by the app; the sketch runs `python -m server`.
- **What's kept:** nothing about visitors: no session row, no activity, no address in the security log
  (`main._audit`); the limiter's hashes live in memory only.
- **Start refusals:** real records, a setup build on disk, pages not served by the app, `FORWARDED_ALLOW_IPS`
  trusting every address (`demo.check_install`, `demo.check_serving`, `demo.check_proxies`).
- **Outside contact:** none; `net` refuses every connection in demo mode, and only the jobs, text-recognition and
  reset workers start.
- **Streaming:** only the tax report streams in demo mode, from data read before the stream starts
  (`taxreport.stream` takes no connection), so no write can happen while it streams.
- **Review:** met (4.1.1, 4.1.3, 11.1.4 anti-automation, 8.3.4 no needless personal data). No finding.
- **Tests:** `tests/test_demo_mode.py` (classes `Table`, `Guard`, `Wall`, `Visitor`, `OutsideDemo`, `SecurityLog`,
  `NoOutsideContact`, `Workers`, `Limits`, `Serving`, `Proxies`, `Docs`), `tests/test_demo_reset.py`, `tests/test_demo_data.py`, and the
  browser check's `demo` part.

### Phone mode
- **Input:** a request made by code in the same process, through ASGI: the engine inside the phone app, with nothing
  listening on a port. `SANGUITY_PHONE=1` turns it on.
- **Who:** the built-in `phone` account, made at the first start (`phone.on_start`), not an admin, its password random and
  never kept. There is no sign-in: `main._session` calls `phone.session` and reads no cookie. The account is checked on
  each request; one not as it was made is a 500, never another account.
- **The mark:** the caller sets `scope["sanguity.listener"] = "phone"` on its request. Only code in this process can: a
  server builds the scope itself, and a header of that name stays a header. `route_policy.mode_of` reads it.
- **Why the variable alone opens nothing:** in phone mode a request without the mark is in a mode with no table, so every
  route, page and file is refused with a 404 (400 for a name that isn't this server's, where public addresses are set), and
  a WebSocket or any scope that isn't a plain request is refused before the app, marked or not (`main.PhoneRequests`).
  `python -m server` stops before it reads or writes anything (`__main__.refuse_phone_mode`). The mark outside phone mode
  is refused the same way.
- **Routes:** deny by default; only `route_policy.PHONE` answers: `GET /api/me`, `POST /api/profiles` and those named
  below, and no page. **Adding a route to `PHONE` needs the security review's sign-off**, as there is no sign-in behind it.
- **Fresh checks:** `phone.session` has no `verified_at`, as its person has no sign-in to repeat. `main.fresh` lets a request
  without one through only when it is in phone mode and `main._policy` found its route in `route_policy.PHONE`
  (`sanguity.verdict` is `ALLOW`). That is safe because only code in the app's own process can set the mark, and because the route's entry in
  that table was reviewed as one its person may use without a sign-in, with the app's own lock in front of it. Any other
  request that asks for a fresh sign-in is refused, as on a server. Of the routes in `route_policy.PHONE`
  only deleting a profile (`DELETE /api/profiles/{pid}`) asks, and it wants the profile's name typed as well.
- **Start refusals:** demo mode on too, a database with any account but the person, or, before the person is made, one with
  a setup code waiting or any profile, as a server's install has before its first account (`phone.check_install`, before
  the start writes anything; `phone.on_start` checks again as it makes the person). The check reads without writing,
  except that a write a stopped process left half done is undone first, by SQLite from its own journal.
- **The key:** handed over by the app at each start (`crypto.keyring.hand_over`), which keeps it in the phone's secure
  storage: no key file is read or made. With none, or another one than the records', the start stops (`atrest.NoKey`)
  and never makes one up; keys refused aren't quoted. It's another one only if neither the pepper nor any document's
  path opens (`atrest.key_opens`): one damaged value isn't a lost key. `phone.holds_records` tells the app, without the
  key, whether the folder holds a profile, and counts a database it can't read as holding some, so no new key is made
  over records. So does an empty or missing database with SQLite's log, the copy below or a profile's files beside it,
  and a start then stops before it opens anything (`phone.check_install`). A journal beside one counts too, but for
  that of a new database's very first write, which says that nothing was there before it (`phone._first_write`).
- **Updates:** a database a newer version wrote stops the start (`phone.Newer`), unchanged. An older one is copied to
  `before-update.db` in the data folder before its schema steps (`phone.copy_before_update`): readable only by the app's
  user, sealed where the database is, and deleted at the first start after 30 days, so a profile deleted since stays in
  it until then. While its update hasn't finished, it's neither replaced nor deleted.
  While nothing may be cleared (below) a database is copied beside one that's there, to `before-update-2.db`, by the same rules.
- **A folder that moves:** on a new phone, and at each app update on an iPhone, the data folder has another path. The
  database keeps where it was (`phone_folder`), and a start rewrites the full paths into the folder (`documents.path`,
  `profiles.watch_file`) before anything reads or clears those files (`phone.follow_folder`). A path outside it stays.
- **Clean-ups at a start:** each start clears what a stop, an old upload or an unsaved photo left. In phone mode one that
  fails is passed over and the next start tries it again (`phone.clean_up`), so nothing it finds keeps the app from opening;
  only its error's kind is logged. While a document's path can't be read, no upload or imported file is cleared as unused, as
  whose they are can't be told. On a server one that fails stops the start.
- **What may be cleared:** one function answers whether anything may be deleted, a file or a row, because of what the database says
  or doesn't, at a start and later (`phone.may_clear`): only where the database is sound, no loss was ever noted in it
  (`phone.lost`, in `meta`), and that could be read. A table that lost a row may have been all that said whose a file is, and once
  its indexes are made again the database looks as sound as any. So the loss is noted before that, and where it can't be the
  indexes stay as they are. The note stays with the database, so nothing is cleared at a later start either: only another
  database in its place, a backup brought back, ends it, and one brought back with such a loss of its own has it noted too. Until
  then the clean-ups at a start, the sweep of unsaved photos and what an undo leaves over delete nothing, and the copy before
  an update is neither replaced nor deleted. What the person asks to have removed still is. The files of an import that was
  dismissed, undone or never read stay on the phone then, but are in no export: that holds only the files of the profile's own imports
  that stand or wait, by what the upload, its job and the import all say (`jobs.placed`). One they don't agree on is left out and counted
  in what the export says, never given to someone it may not belong to. So with watch data whose save the app's end cut short: it's
  marked before it's written (`watch_store.SAVING`), and without its import it's shown to nobody. A profile that's lost from its table
  is told by what its index or someone's access still has; as it can't be named, `GET /api/me` says once that a person may be
  missing, that their files are still here and that a backup brings them back. A table and all its indexes, each as it was
  before the same write, show nothing: only for a profile does the access to it tell.
- **A damaged database:** a start checks the whole of it and makes a wrong index again. With any other fault it writes nothing
  to mend it, and until the next start (`phone.sound`) nothing is cleared and no import is undone. A step of the start that
  damage stops, SQLite saying so or a value that can't be read, is passed over (`phone.step`), logged by its name and the
  error's kind, and not marked as done; the database counts as not sound until the next start. Any other error stops the start,
  and so does damage in what says whose the phone is, or in a step of the schema. Whose the data is, the person, the profiles and
  the notes in `meta` are read from their tables, so a wrong index never
  makes a second person. If the person's own row was lost, they're made again with the id `meta` has (`phone_person`), which their
  settings and private questions go by, and that's noted first as a loss (`phone.on_start`). Where nothing says who they were and
  a row names someone, or an index that couldn't be made again still has their name, the start stops, as it does when a restored database is damaged and what
  it replaced is still there. Each profile there is belongs to that one person, so their access goes by the table of profiles
  alone (`main.role_of`), not by the table of memberships, which damage could close. So do their dose reminders, the time zone's
  notice and which settings are said to be damaged (`phone_damage.people`), whose an export's Only me items are, at its review
  and its save (`phone.person`), and which saved views of Documents stay (`docviews.py`). `GET /api/me` gives every profile that
  can be read, a default for what else of it can't, and says that something is damaged (`damaged`), in words that name nothing.
- **A database that couldn't be checked**, for want of memory, say, isn't called damaged, and an undo isn't refused
  (`phone.faulty`), but no clean-up deletes anything by it either. Such an undo deletes the import's records and its watch
  data, as asked; its uploaded files stay until a sound start. It's checked again when next asked, on a thread of its own,
  one check at a time and once a minute at most, and a fault found stays found. It's also checked again at the start before a
  restored one may delete what it replaced; that start stops where the second check couldn't be made either.
- **A phone with no room at all** (`phone_backup._is_full`): SQLite then can't make the files it needs only to read, and says that the
  disk or the database fails. Whether there's room is asked by writing 64 KB of zeros beside the records, deleted at once, so nothing
  of anyone's is in it; every place then says that the phone is full, a start too, and none says that records are damaged. Damage is
  said once there's room. A change is only said not to be saved (507) where nothing of it is: once its request has saved
  something (`db.saved`), a full phone, damage, a busy database or a bug is answered 500, to look before saving again (`main._answered`), and so is the
  same create sent again with its key, whatever its first failed of by then (`once.py`). What only prepares it, an
  upload's files, doesn't count (`db.step`), nor do the app's own notes and log lines, written outside a transaction.
- **An import that can't be ended on a full phone:** its reason is held in memory and given as its answer, and it's tried again
  after 5 seconds, then twice as long each time, up to 5 minutes, with one line in the log.
- **One damaged row:** a schedule line that can't be decrypted, or is no line, is left out where the others are read
  (`med_reminders.listing`), said on Medications and the Overview by its number alone, and can only be removed, by an editor of
  its own profile. The Overview never says beside one that there's no dose today.
  SQLite's own errors aren't passed over so. A renamed medication takes along what can be read (`medications._kept`). A setting
  that can't be read is at its default, and one that changes how results read (`settings.LOST`) is said in `/api/me`'s
  `damaged`: which, and the name of its profile. A phone doesn't start with another key than its records', so neither hides
  that all of them are sealed with one that's missing.
- **The backup:** six routes of the phone app's own (`routes_phone.py`), which a server's app doesn't have at all:
  `GET` and `POST /api/phone/backup`, `POST /api/phone/backup/done`, and `GET`, `POST` and `DELETE`
  `/api/phone/backup/password`. Each asks for the session as any other; a write needs the app's header too.
- **Medications:** four more of its own (`routes_phone_meds.py`): `GET /api/profiles/{pid}/phone/medications` and
  `…/medications/{key}`, `POST …/phone/doses` and `DELETE …/phone/doses/{did}`. Each asks for the person's role on the
  profile: a viewer to read, an editor to log a dose or take one back. A medication is named by a hash of its name, so no
  path holds one. A refusal never repeats what was sent, and the activity log keeps what was done, not the medication.
- **A medication's schedule:** five more (`phone_schedule.py`): `GET` and `POST …/phone/medications/{key}/schedule`, and `PUT`,
  `PATCH` and `DELETE …/schedule/{rid}`: a viewer to read, an editor to change. A line is checked by the self-hosted app's own
  rules (`med_reminders.check`, `stale.check`) and found only by its own profile and medication; one changed since is refused.
  The activity log keeps what was done and how many times a day.
- **Reminders:** one more (`routes_phone_reminders.py`): `GET /api/phone/reminders`, the next moments a dose is due over the
  person's own profiles, and a backup's, and those of the last 12 hours that still stand, for the phone's own notifications. Each says what a server's notification says: the
  profile's name, never a medication. Its id is a keyed hash. On a phone a schedule's times are the phone's own clock,
  whatever zone a line was saved with, for reminders as on Today. A profile or a line that can't be read costs only its own
  reminders: the answer names the profile, and the log holds the profile's number and the error's type.
- **The Timeline's routes:** two of the phone app's own that only read, `GET /api/profiles/{pid}/phone/timeline` and
  `/phone/records/{event}` (`phone_timeline.py`), and four of a server's that change what's shown, never what was imported:
  `POST` and `DELETE` of `/edits` and of `/same`. Each asks for the role on the profile as on a server, finds a record or an
  edit only in that profile, and has its undo. `/edits` takes a rename, a date and a hide of one record there
  (`routes_edits.PHONE_EDITS`); any other correction is a 404. An answer holds plain words: a letter's or message's HTML
  is read for its text (`plainwords.py`), with no address, picture or script left. A search is logged nowhere.
- **Labs:** two more of its own (`routes_phone_labs.py`): `GET /api/profiles/{pid}/phone/labs` and `…/labs/{key}`; and
  `PUT /api/profiles/{pid}/latest/seen`, the web page's, which marks the results as looked at. Each asks for the person's
  role on the profile, a viewer's. A lab is named by a hash of its name, code, unit and source, so no path holds one. A
  choice there isn't is refused without repeating it.
- **Overview:** one more of its own (`routes_phone_overview.py`): `GET /api/profiles/{pid}/phone/overview`; and
  `PUT /api/profiles/{pid}/news/seen`, the web page's, which marks what a file brought as seen. Each asks for the person's
  role on the profile, a viewer's. The answer is of that profile alone, but for the age of the phone's last backup and what the
  app has to tell (`phone_more.notices`): that something is damaged, in `/api/me`'s words, or that the time zone is another.
- **Documents:** six more of its own (`routes_phone_documents.py`): the list, one in words, how many pages it has, a page of
  it as a picture, a plain copy and that the copy is done with. Each asks for a viewer's role, and answers only for a
  document of that profile's own list: any other, one whose records are hidden among them, is a 404. The server's routes
  that give a file whole or delete one aren't open. Opening a document, a page of it or its copy is logged as on the web
  page; a search isn't.
- **A document's page** is drawn by the phone's own code, called where every file is read (`ocr.picture_of`, through
  `sandbox.run`): on Android in the reader's process, never in the app's. What comes back is another's word: at most 12 MB
  in all, and by its first 33 bytes a PNG of at most 4096 by 4096 pixels, or it isn't shown (`phone_documents.is_picture`).
  The rest of it isn't looked at here: the phone's own decoder reads it, in the app's process. The reader is told the file's
  type, not its name. A page waits at most 10 seconds for a file that's being read, never stops it, and is then done or
  refused within 30. How many pages a PDF has is counted there too, in 10 seconds after a wait of at most 5, only when
  asked, and one that couldn't be counted isn't tried again until those pages are dropped. The last pages, 30 MB at most,
  are kept in memory alone: `phone_documents.forget()` drops them, for the phone app to call as it locks, and so does its
  stop.
- **A document's text** is shown as plain text, its controls and direction marks taken out. A web page or any other type isn't
  shown at all.
- **A document's copy** is plain on purpose, and the app says so first. It's in `document/` of the temporary folder (mode
  700, the file 600), one at a time, and deleted when the app says it's done with it, even once the person's access has
  ended, before the next, when its document goes with an import that's undone or its profile is removed, after a failure, and at each start. Of a file whose seal doesn't open
  nothing is shown, and no part of a copy is left.
- **The backup file:** everything on the phone, all profiles, in one file (`phone_backup.py`): a backup's archive sealed
  as an off-site copy is, under a random key made for that file, then a part that holds this key and the keys to the
  records. Without a password that part is in the clear, so whoever gets the file can read it all: it's as private as
  the place it's kept in, and the app says so. With a password the part is sealed under it (Argon2id, 64 MB, 3 passes
  and 4 lanes, a new salt in each file), and only the password opens the file. The costs are the app's own, never read
  from a file, so a file can't make them cheaper, or dear enough to stop the phone. It's made in the app's temporary
  folder (mode 700, the file 600), read back whole before it's offered, and deleted once the app says whether it was
  saved, or cleared by the next one or the next start. While it's made, the archive is there too, its fields and files
  sealed as in the data folder.
- **A file that's gone or damaged** on the phone doesn't stop a backup: its answer says how many of each kind are missing from
  it or damaged in it, never which (`phone_backup._lacks_said`), and the status keeps that until a whole one is saved.
- **What an older file gives away:** its own records, and the phone's keys, which open what's sealed on that phone, but no
  other backup: each has a key of its own. So a file with a password says nothing of the records to someone who also has an
  older one, without a password or with another. Setting or changing the password changes no file already saved: one saved
  without still opens without.
- **Who made a file:** a file without a password doesn't show it. Anyone can make one that's whole and opens, with records
  of their choosing, and a restore takes those as they are: it checks that they're laid out as the engine's own, not that
  they're true. Its tables, indexes and triggers have to be what the schema steps up to its version make, each of them and no other
  (`backup.layout`: the words of each, without comments and spaces), so a released step's statements can't change: `tests/test_phone_restore.py` `Layout` holds
  them. An update that it says is under way holds nothing on a phone, which has none (`updater.at_start`). A password shows only that whoever made the file knew it. So whoever can write where a file without one is
  kept can change it, or put another in its place, unseen. And the keys to the records come with the file: after a restore of
  a stranger's, what the phone keeps from then on is sealed under keys its maker knows, so it's no secret from them if they
  ever get at the phone's data or an update's copy of it.
- **What's saved on an iPhone** is on the drive and not only in its cache (`fullfsync` and `checkpoint_fullfsync` on each
  connection that writes, `db.whole_drive`), so a power cut doesn't lose a write that was said to be saved.
- **Restoring:** the host gives `phone_backup.restore` its copy of a file from anywhere, and the password as typed where the
  file has one, with the engine stopped. Its bytes are taken for hostile: the layout and sizes are checked before anything is
  decrypted, the archive must be sealed and unchanged, and of it only `sanguity.db`, `profiles/`, `build/` and `languages/`
  are written, as plain files, into a new folder beside the data (mode 700). A database with a trigger or table the engine
  doesn't make, before or after it's brought up to date, with any account but the built-in one, with files of a profile it
  never made beside it, or that the file's keys don't open is refused. So is one that SQLite's own check finds a fault in
  (`PRAGMA integrity_check`, before the tables are read), but for a wrong index: those are made anew, as nothing is lost with
  one (`phone_backup._sound`). So is one with a row that names a file anywhere but in the folder it belongs in, whatever
  state the row is in (`phone_backup._files_inside`: photos, insurance cards, uploads and their lists, documents, a profile's
  watch file and its slot). That's asked before it's brought up to date and again after. So is one the first screen couldn't
  be answered from, as the old records are gone by the time it's asked: a value that isn't of its column's kind, a number or
  an id past any a phone could have reached, an install setting that can't be read, or an account held at a step a phone has
  no screen for (`phone_backup._rows_fit`, `_screen_opens`). A setting of the person's own that can't be read is taken out
  instead, so it costs that setting and not the backup (`phone_backup._drop_unreadable`), and a document's path that can't be
  read stays as it is: it's found by nobody. A backup whose manifest says a later version made it is refused as that, before
  its contents are judged; only that answer is taken from it. Too little room is said first. What's said names no password,
  key or path; what's logged is an error's kind. A refused file leaves the data here and the keys in use as they were. It
  stays in the app's temporary folder, so another password can be tried, until the app removes it as the page is left, or the
  next start clears it. A restore that waits is cleared only once the other file's keys and the first piece of its archive
  have opened. Damage further in, or in what the archive holds, is found after that: the waiting restore is gone then, and
  the data in use still isn't touched. The restored data keeps the password that opened the file, or none, whatever its
  database says. If the file's keys open the records already here (only the key was lost), nothing is unpacked and those
  stay, as they may be newer. The file stays then until the next start, for the app to ask about.
- **A backup in place of records that open:** only where the host passes on that the person chose it (`replace`). The engine
  never decides it, not from damage either. The file is checked in full first, as any is, so one that's refused changes nothing,
  and the records here are moved aside and deleted only once the backup has opened. As the phone has its key already, no new key
  says that the app got as far as keeping it: the restore is settled once it's said to be whole. It's put in place only with
  every key it needs, not its first alone, since what it replaces goes once it has opened. If it never opens, bringing a backup
  back without that choice makes the old records the data again, where the file's keys open them.
- **A restore stopped part-way:** the restored folder takes the data's place by renames at the next opening
  (`phone_backup.before_start`), only once the app hands over its key. The old data is kept beside it until the engine
  has started on the restored (`phone_backup.opened`), and is put back if that key never comes. Until
  then the app is told so (`phone_backup.restored_waiting`): it makes no new key, and offers another backup if this one
  doesn't open. A database the keys don't open is cleared only when it has no profile and nothing beside it may be
  records (`phone.may_hold`).
- **The backup password:** optional, 12 characters or more, and not on the list of breached ones. It's kept sealed with
  the data key (`phone.password`), so making a backup doesn't ask for it. It's in one answer, `GET
  /api/phone/backup/password`, with no fresh check behind it: the phone's own lock is in front of the app. A refusal
  never repeats what was typed. One that's kept but can't be read stops a backup; a file without a password is never
  made in its place. Setting it waits while a backup is being made, as a file without one would then hold it, sealed
  under keys in the same file. The copy made before an update can still hold an earlier one, sealed, until that copy is
  deleted.
- **Reading a file:** the app doesn't unpack, parse or decode a person's file itself, except as said at the end. It looks at
  a file's size and first 1,024 bytes to tell its type, and searches the first 256 KB of an `.xml` for the words that an Apple
  Health export starts with (`cycle_tracking._is_health`). It hands the work to a reader the phone app gives it
  (`sandbox.reader`, `server/reader.py`). On Android that's a process of its own that can open nothing of the app's; on an
  iPhone, where an app can start none, a thread. With no reader, or one that doesn't say it's up within 30 s, nothing is read,
  and the app says so (`sandbox.NoReader`): it never reads the file itself instead. A person can end a reading
  (`sandbox.stop`). At a save, either ends the save, and nothing is saved.
- **What the reader gets:** two open files, both without a name before anything is written to them (`sandbox.nameless`): the
  job, and the person's files one after another. The job is JSON: which function of the engine and its arguments, the four
  upload limits and the clock. No path of the app's, no key to the records and no profile's name is in it. The arguments of
  an import (`jobs._read`) are:
  - with every file: the files' names in the upload and the zips they came from, the importer if one was chosen, whether cycle
    tracking is on, the lab names this profile keeps as reported (`labmap.as_reported`), and which files the app may offer as
    documents;
  - where no importer was chosen, the spreadsheet columns matched before, with their headers and when; at a second read, what
    was chosen at the review;
  - only with a file that may be a payments file, by its name's ending (`_payments.ENDINGS`: `.csv`, `.tsv`, `.txt`, `.ofx`,
    `.qfx`, `.qbo`, `.qif`) or, whatever its name, by starting as an OFX or QIF file does in its first 1,024 bytes
    (`jobs._brings_payments`), and never for a PDF, a picture, a zip or a file of Sanguity's own export: the 30 commonest
    words of the names of the profile's own claims' providers, a code of that profile's alone, made one way from the app's
    secret, that a payments file's accounts are told apart by, and what was chosen from payments files before.
    All the files of an upload are one job, so whichever is sent with a payments file is read by a reader that has this too.
- **What the reader says is untrusted**, as a file could have taken it over. Each part, and where the app checks it:

  | What it says | Checked in |
  |---|---|
  | A frame: its kind, its length, and all it may send in all | `sandbox._Answer._next`, `heard`: each kind only where it may come, its length before any of it is read, 64 MB for an answer, 64 KB for words |
  | JSON | `reader.decode`: its size in memory estimated first, only the values `encode` writes, no `NaN`, never a span of a file |
  | Its time | `sandbox._Answer._wait`: 10 minutes of the app's own running time (longer only for an export being downloaded). A wait counts as 2 s at most, so a phone that pauses the app doesn't use it up |
  | A refusal's words | `sandbox.told`: 4,000 characters at most, without control characters and direction controls, a tab as a space; shown as text. The same for a review's notes, a zip's refusal and a job's message (`jobs._explain`). Only what the app's own code said: an error of Python's or of a parser's is a general sentence (`tracebacks.said_by_the_app`) |
  | Where it crashed | `sandbox._places`: only the engine's own file names and line numbers reach the log |
  | What a zip holds | `uploads._unzip_apart`: how many files, each path as `clean_path` leaves it and in the zip's own folder, each file's size, all of them together, and no more than a zip of that size may hold; `uploads.finish` refuses two of one name |
  | An Apple Health export without its cycle records | `uploads._rewritten_apart`, `_handed_apart`: bytes alone, never more than there were |
  | A PDF's pages | `ocr._counted_apart`: a whole number, or one of two words; else it's unreadable |
  | Files kept as documents | `phone_keep._checked`: for each file what it was asked as, in order: a PDF opened, with nothing sent; a picture of the kind it came as, by its first bytes, at most 64 bytes longer; or the pages joined, a PDF of the photos' size and 4 KB a page at most. Or a refusal in words, with one of three statuses. Else it's refused, and the files stay where they wait. Before they're offered, `phone_keep.refused`: of each picture nothing, or why it can't be kept in at most 2 KB. So too of a picture or a PDF that was beside what was read |
  | A document's words | `phone_words._Partly.page`, `_ended`: how many pages there are, once, before the first; each page the next one, 100 at most, whether all its words could be read, its text without control characters and all of them 200,000 characters at most; then how many pages there are, or a reason among its own words, in 1 KB; 2 MB in all. Else it's counted as a reader that died, and nothing of it is kept |
  | The importer it picked | `jobs._read`, `_check_answer`: a registered one, said once, the one in the answer and the one asked for |
  | The records | `jobs._check_answer`: `importers.check` again in the app, and `importers.beyond`: only the kinds that importer brings. The shape of each record and its details. At most 10,000 notes. Sanguity's own export only from an upload with its `data.json`, and by `export.check_parts`, as on a server |
  | An export's records, one by one | `phone_try.tidy`: each part the records, the corrections and the app's pages take apart has the shape they expect; a part a real export doesn't need is left out, and one it does need refuses the file |
  | Whether it can be shown | `phone_try.shown`: once it's put back, in the transaction the review undoes, the profile's records, Timeline, Labs, Medications and the reminders are built once, and again at the save: in another copy before it, or, without room for one, before it's committed (`phone_try.saved`). If that fails and didn't before, the file is refused, and nothing is saved |
  | An export's settings | `phone_move._settings_read` in the reader: 1 MB, 12 levels and 50,000 values at most, or all are left out. Then in the app `phone_move.cleaned`: the same limits again, an answer past them refused; then each by its own check in `settings.SETTINGS`, as if it were typed; one refused, or with a list of over 1,000 entries, more than any setting takes, is left out alone and said by the app's name for it, one that isn't a profile's setting is only counted. The birth date, heights and due date are checked together, and again with those the person chose in the profile, which win |
  | An export's watch data | `phone_move.clean` in the reader: only the fields a watch summary has, each entry in its shape, any other left out and counted, as is a daily measure in another unit than Sanguity's own for it. The app asks the same of the answer (`phone_move.watch_ok`) and refuses one that isn't so. A logged dose must say its time with an offset, and one of a time to come is taken out. Its unit and the app it's from stand on the pages as they are, so a unit is one plain line of 30 characters at most and the app one the receiver writes; another is taken off the dose, a unit with its amount, which the note counts. At most 100 a day and 50,000 in all are kept, the newest, as the pages and the reminders go through each; the app holds the reader's answer to it (`phone_move._past`). The review says how many are of today, with the typed ones, as those can stand for a dose of the schedule |
  | ECG recordings | `importers.in_child`, `ecg.sound`: 5 MB each unpacked at most, numbers alone, each key once, the total samples and bytes; refused anywhere else in the answer |
  | Cycle records | `jobs._check_answer`: taken out unless tracking is on |
  | Payments: what to choose from, what was chosen, the signs | `_payments.offered`, `clean_choice`, `jobs._check_answer`: only what the person asked for is remembered |
  | An export's photos, of the journal and of insurance cards | `journal_photos.taken`: as many as asked for, each the kind of picture it was by its first bytes alone, and at most 64 bytes longer than it was. Shown only as a picture of that kind |
  | Someone's own Only me items | `visitprep.own_groups` at the review, which counts them (one person is here, so they're no secret from anyone else), and as they're put back. At the save they're read again, and put back only if they're what the review was told (`jobs._save`) |

- **What the review tells:** nothing is saved before the person has seen it and agreed. What an export's corrections and
  other parts would change is found by putting them back as a save does (`export.restore`) in a transaction that's
  undone (`export.tried`), and told from the rows that wrote (`phone_review._put_back`): each change to a record names
  it as it is here, the file's names in quotes with none inside them, twenty at most and the rest counted. What changes
  a medication already here comes first and is never only counted (`phone_review._Meds`): its own changes, its
  supply settings, and each schedule line, the doses and the side effects the file adds to it, with their amounts and
  times, whether the export has it under the name it has here or the one it has once the export is in
  (`phone_review._Records.whose`). Those for a medication that isn't here are counted, and it's named. Whether one is among
  those taken now is always said where that changes (`compare`). An export with more of these than can be shown can't be
  added. A dose later than now is left out, and said (`med_log.ahead`). A dose or a schedule line that
  came from a file says so where it's shown, whoever the file says wrote it (`med_log.filed`). The try is in
  a copy of the database (`phone_try.aside`): SQLite's own temporary one, gone as it's closed, its values sealed as they
  are, in memory or past 16 MB in a file without a name. No other write waits for it. Where there's no room for a copy
  it's in the database itself, and only what's gone after the try is fetched in it: the words are worked out once it's
  undone. Of what fails there, only a refusal of `export.restore`'s own is shown in its words. A pick of
  the reader's or the engine's that the person wasn't shown isn't applied (`phone_review._applied`). A file's names and
  words stand in quotes in the app's sentences, a reader's own reason for refusing the file (`jobs._names_quoted`)
  and the column names it lists (`common.column`) included, and among the choices, and each choice says whether it's the app's own
  (`"own"`).
- **While an import is saved** other writes wait, on a phone for up to 30 seconds (`db.PHONE_WAIT`): it's one transaction,
  and its pages are built from what it wrote before that's kept. One that still can't get in answers 503 with
  `"busy": true` and a sentence, and can be asked again.
- **An answer lands on what it said:** an option made of the records' or the file's names has a value that stands for what
  it means, hashed with the app's key (`phone_review._values`), never for its place in the list. Where another import
  changed the list meanwhile, an answer goes to the option it was given for, or answers 400 where that's gone.
- **Agreed to as it was seen:** each review has a mark, a digest of what it shows and asks and of what's picked
  (`phone_review._marked`). `add` has to send it back: without it, or with one that isn't the review's any more, it answers 409
  with the review as it is, and saves nothing. So a second tap never saves what a first one had read again. It's looked at once
  more when the import's turn to be saved comes (`jobs._save_agreed`).
- **A body's JSON:** NaN, a number past any float's and more than 32 levels are a 400 for every route (`main._json_kept`).
- **What the app can't tell:** whether what's in the records is true. A file can say anything of the kinds its importer
  reads, and the review is where a person sees it. Nor whether a reader left something out: it could say that an Apple Health
  export can't be read or has no cycle records, and that file then keeps what it held, or give a photo back with its details
  still in it, as another picture, or as something that's a picture only in its first bytes, up to 64 bytes longer.
- **What isn't bounded on an iPhone:** memory, and one long call. A thread shares the app's memory, so a file that takes too
  much ends the app, not the reading alone; nothing was saved by then. A thread also stops only between two steps of Python.
  One long call into C, such as a pattern searched for in a long text, can hold up the whole engine until it returns, and the
  time limit and `sandbox.stop` with it, as they run in the same process. And nothing there keeps the reader from what the app
  has: the records, their key and the network are in the same process, so the checks above are on the answer to an unusual
  file, not a wall. On Android the reader's memory is capped at 1.5 GB over what it starts with (`reader._cap_memory`), and
  stopping it ends its process.
- **Left on disk while reading:** nothing plain with a name. What's unpacked is sealed as it arrives, and gone if the zip is
  refused.
- **Still read in the app's own process:** a picture added as a document (`doc_add._picture`), its header and blocks, to take
  its place and camera out. The server's route isn't open on a phone: there it's only the pages the app has just scanned, JPEGs
  it wrote itself, of which nothing is decoded. A photo or a PDF picked to be kept as a document (`phone_keep.py`) is a stranger's, so the
  reader does it all (`phone_keep.looking` before it's offered, `checking` as it's kept), and the app looks at its size and its first 1,024 bytes alone. Whether a file
  picked as records is a phone's backup is told by its first 4 and last 8 bytes (`phone_backup.is_one`): it's refused, and nothing of
  it is opened. An export's photos are read by the reader (`journal_photos.stripping`).
- **Adding files:** two routes of the phone app's own (`routes_phone_add.py`), and six that every import has: its jobs, their
  `discard`, the imports and their `undo`, and the upload limits. Each that names a profile asks for
  the person's role on it, as on a server. `POST /api/profiles/{pid}/phone/add` takes the names of the files picked, and
  `POST /api/phone/reading/stop` ends one import, being read or waiting: by its job, which asks for the editor's role on that
  job's profile, or by the key the app gave the add that isn't answered yet. It never ends another, one being saved, or a
  document's page. An import is saved by its review's `add` alone, which refuses while something is still asked, or, where its files hold no records but are
  photos or PDFs, kept as documents by `keep`, which asks for the same role; `confirm`
  and `reread`, the web page's, aren't open. `add` has a file read again with the answers too, which saves nothing. Where a
  spreadsheet was read with columns remembered from an earlier one, the review says which, and picking them again is one of
  its answers.
- **Typing in:** `GET` and `POST /api/profiles/{pid}/phone/type` (`routes_phone_type.py`), and adding, changing and removing a
  medication of their own (`/medications/own`). Each asks for the person's role on the profile. Results and a visit are taken
  as text alone, a hundred results at most, each field with a limit and without control characters and direction controls, and
  saved only with the mark of the answer that said them, so what's said back is what's kept. An answer to a question counts
  only for that question and for what it named. A medication added or changed on the phone goes through a route of the phone's
  own (`routes_phone_own.py`, `phone_own.py`), which cleans its texts the same way, hands it to the server's and answers its id
  and its page's key alone. A change needs the version its page gave; a refusal names the field, never what was typed. Removing
  one takes its schedule, supply settings and links to documents in the same transaction, and is refused, with nothing written,
  while a dose or a journal entry hangs on it, read from their tables,
  so a wrong index hides none. The text of a body that can't be read isn't repeated in the refusal, on either.
- **Scanned pages:** `POST /api/profiles/{pid}/phone/scan`, an editor's (`phone_add.scan`): the JPEGs the app left in `scan/` of
  its temporary folder, `0`, `1`, …, become one document of that profile, an import of its own with its undo. The request holds
  how many pages there are, a title (200 characters, controls and direction marks taken out) and the paper's day, tomorrow at the
  latest; no path. Any other number of pages there refuses the whole (409), so pages left of one person's scan never go along
  with another's. The folder and each page are opened without following a link; anything in it that isn't a page refuses the
  whole too. A hundred pages at most.
  What it can be made to do is add a document whose words and picture are the sender's; none of it becomes a record.
- **A scan's plain pages** stay when it can't be saved, on purpose: the paper may be gone by then. They go once it's saved, when
  the person gives them up (`POST /api/phone/scan/done`, which only removes that folder), and at the next start
  (`phone_add.clear`). Of a refused scan no upload, document or sealed page is left (`phone_add._drop`), and what a stop in the middle leaves goes at the next start
  (`phone_add.sweep`). Its upload is made by the request itself, so whether anything else uses it isn't asked: another document's
  damaged path refuses no scan.
- **Words in documents:** read in the background (`phone_words.py`) by the phone's own code where every file is read
  (`ocr.words`, `ocr.read_handed`), one document at a time and only while nothing else is read or added: an import, a page to
  look at and the app leaving the screen each end it at once (`sandbox.run`'s `gives_way`), so a file made to be slow to read
  holds nothing up. On an iPhone one long call goes on to its end, unheard, and the next reading starts after 2 s at most. A
  document that ends its reader goes behind the others and is tried again after ten minutes of the app being open, or 20 seconds after
  it's next opened. A page that does so three times is given up and counted as one that couldn't be read, and the next one is read;
  after three such pages, or where the reader never got as far as opening it, the document is done with, and its page says what isn't all there. One with which the whole app ends is
  tried once more, as nobody knows its page the first time. Each time one died, the reader is
  given an empty page of the app's own first (`phone_words._reads_its_own`): the try counts only where it gets through that, so each document's tries
  come to an end whatever the others do, and a fault of the phone uses up none. The pages read of one that was
  cut off are kept in memory, of 25 documents at most, and written down in its `document_text`, sealed: as it's cut off, and every five
  pages or ten seconds. They're gone on with only where the document's file still holds what they were read from (its SHA-256 is
  sealed with them), so no document gets another's, whatever was removed, undone or restored in between; anything else there is
  passed over, and it's read from its first page. A search looks in none of it until the whole is read. The memory's go once it's read, or it or its profile is removed, and at a restore
  and a stop (`phone_words.forget`). A hundred pages of a document are read at most, and for 900 seconds in all, over all the times it's read on (`phone_words.SECONDS`; a server's 300 stay). How many of them
  couldn't all be read is kept with its words (`document_text.why`) and said on its page and its row, as a number alone. The words are kept sealed as on a server, used to find the
  document and never made a record or shown as its data. One document's words that can't be opened are passed over by a search,
  which answers with the others, and that document's page says so. `GET /api/profiles/{pid}/phone/words`, a viewer's, only says how many
  of that profile's documents wait. The log holds the kind of an error alone.
- **What's taken from disk:** the plain copies the app left in its temporary folder, `adding/0`, `adding/1`, …, as many as were
  named, and no more (`phone_add.add`). No path is in the request. The folder is renamed out of the way first, so the next
  files picked can't get mixed in, and opened without following a link; so is each file, which must be a plain one when it's
  measured and again when it's opened.
- **A picked file's name** is another app's word. It's shown, and its ending tells the importers what to try. It's kept as one
  part of a path (`phone_add.clean`): without slashes, control characters and direction controls, 200 bytes at most. Two of
  one name are told apart. It's sealed with the job, for the app to say what was being read, and it's never logged. A job that's
  turned down, or stopped while no file of it is being read, keeps no name.
- **What ends an adding:** the plain copies go as each is sealed, and their folder when the request ends, whatever came of
  it (one that can't be renamed is removed where it stands, and the phone is said to be full): they're taken before anything
  of the request is looked at, so a profile that isn't one, or a phone too full for its
  database, leaves none either (507, in words). A refusal, a full phone, a file that can't be read or a person who stops
  it leaves no upload: in phone mode nothing is set aside to offer as a document (`jobs._sets_aside`). A file nothing
  could be read from, beside one that was, stays sealed in the import's upload and goes with its undo. A process ended at
  any moment leaves at most those copies and sealed files: the next start removes the first before anything can stop it
  (`phone_add.clear`), then the upload it was making (`phone_add.sweep`, by a note in `meta` that's there until its import
  is queued), and marks a job that was being read as failed, with nothing saved. One that was being saved is back at its
  review.
- **One reader at a time** (`sandbox._in_turn`): a second file waits, in the queue or to be unpacked, so two never take a
  phone's memory together. They go in the order they asked, and a document's page or count only when no import waits. A turn is
  given back whatever ending its reader does.
- **Undo:** it takes back everything an import wrote for the profile, in every table, while it's still as the import left it
  (`phone_undo.py`): an export's corrections, journal, doses, schedule lines, medications and changes to them, supply settings,
  bills and plans, family history, insurance cards, questions for visits (the person's own too) and document details, tags,
  links and rules, and what was chosen at its review. The tables are read from the schema: those left out are a short list, each
  with its reason (`NOT_NOTED`), and a test holds the schema to it. What an import wrote is noted with it, sealed
  (`imports.note`); its undo deletes what it brought, and puts back what the person had where it changed or removed that, in
  the undo's own transaction. What it only found here already goes with the import that brought it. Where a later import has
  replaced a row, what was there before goes to that import's note, so undoing them in any order ends the same. One the person
  removed and a later import brought again goes with the later. A match or choice made at a review stays while an import that
  made it or was read with it does, and none is put back once those are undone. A photo's or a card's file is removed once
  that's committed, unless another row names it.
- **What undo leaves:** what the person has changed since, and what something of theirs hangs on (a visit's questions with one
  they added, a tag on a document of theirs). The review of an import once it's saved, its entry in the history and undo's
  answer say so alike, by kind and number (`phone_undo.left`). Where a medication of their own stays, they say too that the
  schedule and the doses the file brought for it go (`phone_undo._Plan._bared`).
- **What an import brought and can't be read any more** (`phone_undo._damaged`) closes neither the list of imports nor its undo,
  and another import's entry is worked out from what can be read. The row goes with its import, or gives way to what it replaced,
  as the person can't use it. One stays where a plain column says the person changed it, or where none could: a tag, and a
  photo's place. The list, the review and undo say by kind and number what stays; before an undo what goes is said too.
  Nor does an import's name, its job's summary, its upload's list of files or an undone one's entry (`history._kept`): there's
  less to say of it then. A document whose place can't be read may be in any upload, so an undo leaves the uploads' files.
- **An undo beside another import's damage** puts what the person has set on a medication back by what can be read
  (`phone_undo.medicines`). Where the import's own note can't be read either, it's refused, in the note's words, and changes
  nothing. So is one whose changes in place can't be put back, as what a record was before can't be read (`phone_undo.cant_put_back`);
  the history says that beforehand.
- **A medication that gets another name** takes its schedule, logged doses, side effects and the rest along: by an export
  (`export._follow`), by an import's undo (`phone_undo.settle`) or by the person's own rename, and as that's taken back
  (`phone_undo.corrected`). The notes of the imports here say what each was set on, by that medication's records
  (`phone_undo._set_on`): where one is made of two, or two of one, each goes with its own (`phone_undo.parted`). What hangs on a
  hidden medication stays with it, and goes along as it's shown again (`phone_undo.shown`). A note from before the notes said it
  is completed from where that import moved things from (`phone_undo._known`). Beside a record or a correction that can't be read
  (`phone_undo.unsure`), what was set on it stays by the name it was set on. Where a file gives only a newer record another name
  and one it was set on is still listed under the old, it stays there and goes on (the person's own rename takes it along). What
  a file says a correction took along is kept of none, and one that's here reads only as far as it has its form (`medications.sound`).
- **Whether a schedule line may remind there** is decided in one place (`phone_lines.told`), after a file's import, its undo, a
  correction of the person's, the taking back of any that can change what medications there are (a file's that joined two records
  too, whatever kind it says they are: `routes_edits.MED_EDITS`), and a stop of their own medication: how things are is compared with how they
  were, whatever moved the line. Whether it reminds is asked as the phone's reminders ask it: by the listings shown, a strength that has
  stopped among them, a medication on hold, and the person's own day. It's paused until the person resumes it where it reminds and didn't before, where none of the
  medication's records is one it was set on, where those are two medications by now, and where that can't be read; so a rename of
  the person's own beside a damaged record pauses it too. Records that came in under one name are one medication, and one that's joined
  into another is still of what was set on it; the name the person gave that one counts for nothing else (`phone_lines.compared`). What's said of an undo beforehand counts the records the import changed in place as they'll be put back
  (`phone_undo._then`). Only what
  a change had itself stopped or paused runs again as that change is taken back, with the medication made of the same records as
  before. Each line that's paused, stops or runs again is said, and so is what's under another name than it was, before (in the review and the
  history) and after; not where the person renamed all of a medication, or an undo gives it its name back. That a medication is gone, and
  the schedule left under its name, is said too where it couldn't be seen before for what can't be read. The answers have it as a list
  of sentences, the paused ones first, at most 20 and one that counts the rest. A line the person resumes, or saves with changes, is set
  anew on the medication it's under (`phone_lines.set_anew`).
- **What can't stop an undo:** what an import brought is taken back before anything is asked, so nothing it brought is a reason to
  refuse. A note that can't be read isn't taken for none: undo refuses, changes nothing and says a backup can be restored. The note
  is read as data: its tables are those noted, its columns only those the table has. Where not even what can be read of the
  profile's records can be put together, undo goes on without what it would have asked them, that note too: it's the way out.
- **More** (`routes_phone_more.py`): seven routes, each asking for the person's role on the profile. `GET …/phone/changes` lists the
  corrections and same-result decisions from their own tables, so one whose record is hidden or gone can still be undone; its
  sentences hold what an export says, as plain text. `GET …/phone/also` counts what has no screen.
- **The profile's fields:** `PUT …/phone/profile` takes the name, birth date, sex, the four units and the person's own ranges, by
  those keys alone, and changes each through the function its own route has, with its checks and its entry in the activity log. No
  other setting can be named, an install's least of all.
- **Removing a profile** is `DELETE /api/profiles/{pid}`, as on a server: the owner's, its name typed again, everything of it in
  one transaction. What it takes is counted before, hidden records too, and whether the last backup has all of it is told by the
  backup's own digest. The activity log's entry for it has no name, and the database's write-ahead log is emptied after it, or at
  the next start if something was reading it. The copies made before an update go too, once the removal has worked and only
  where anything may be cleared; else they stay, noted in the removal's own transaction (`phone.copies`, in `meta`), the first
  start that may delete them does, and the answer says so (`said`). The rows of each of its tables are found without an index,
  as one that lacks a row would leave it behind; where SQLite then finds the index wrong, that's damage. A removal that damage stops has removed nothing, and says that.
- **A whole profile brought** (`phone_move.py`): on a phone, an export's settings, watch data, home readings and ECG recordings come
  with its records. The settings come only into a profile without records, nothing the person typed, scanned or scheduled among
  them. A setting they chose there stays, and what comes has to fit with it; the review names those that stay where the export
  says something else, and those left out. Any other profile keeps its own, and the review says so. The review lists what comes
  about the person first, under their name.
  - **Someone else's export:** where the export and the profile both have a birth date and it isn't the same, the review asks first
    whose export it is. Until that's answered nothing else is asked, and nothing can be added; "Someone else" adds nothing.
    What the review says of the settings follows the answer, a birth date that changes with it too.
  - **The settings change how results read** (own ranges, sex, units), so they're part of what the review shows and what its mark
    stands for: each own range and each lab name has a row in words, all of them, and a note says which results the ranges
    judge. One changed meanwhile has the review read again before anything is saved (`phone_move.stamp`). The pages are built
    once with them, as with the records, before they're kept.
  - **The units** are the person's, not the profile's, so each comes only while the person has chosen none there, and the review
    says they're for every profile where there's another. Own ranges are the person's or the export's as a whole, never both, as two
    sets can contradict each other; the review says when the export's don't come.
  - **A typed dose of an export** (`data.json`) for a time over two hours after now (`med_log.WINDOW`) never stands for that time, so
    the reminder stays (`med_log.beside`): one taken comes without the time, beside the schedule, and one skipped is left out. The
    review says how many there are, and how many of the other logged doses it adds, typed or a watch's, are of today.
  - **An export without its README.txt** brings its records alone, and the review says its settings and watch data are left out.
  - **What doesn't come:** the phone's own settings (time zone, lock, reminders on or off) and any other of an account's, which an
    export doesn't hold and which count as unknown in a file that names them; the
    remembered choices of payments files (`phone_move.STAYS_BEHIND`), which would answer questions the person is asked later and
    count so too; and cycle records, which are taken out of an export as it's added (`export.strip_uploads`).
  - **Undo** takes the settings and units back with the rest, but for those the person changed since.
  - **On a server** nothing of this runs. Its export says in `settings.json` which units its maker sees (`"_display"`), where they
    chose any: units alone, nothing else of the account's.
- **The export** (`phone_export.py`) is plain on purpose, and the app says so first. It's in `export/` of the temporary folder, for
  this user alone, from the asking until the app is done with it, its profile is removed, the next is made or the engine starts,
  whichever is first. One that's stopped or fails leaves nothing. The answer's path ends in the name it's saved under, which has the
  profile's name in it.
- **An export of damaged records** is made as far as they can be read. The rows are copied as they're kept, their fields sealed, to
  a database in the same folder, only the one profile's and the accounts' and `meta`'s, and that's deleted before the file is handed
  over. A row counts as this profile's only where its own number says so. Every sealed field and file of the profile has to open
  first; one that isn't sealed counts as damaged, and a start leaves it so (`atrest.seal_everything`), but for the first after an
  update, which seals the fields its schema steps left in plain. What's missing is said by its kind, in the answer and in the zip,
  and that something may be where the damage doesn't show what or whose. Before a start makes a wrong index again it notes which
  tables lost rows the index still had (`phone.lost`, in `meta`), so that's said too. Reading stops at a limit, so a damaged page
  can't make it go on for ever or fill the memory.
- **A record that can't be read** (`phone_damage.py`): a route that names a profile answers an unexpected error with 409 and
  `"damaged": true` where something of that profile, which must be the person's own, doesn't open, or SQLite finds the database
  damaged; an undo of an import, a removal, a scan and a change to a medication of their own say that nothing was undone, removed,
  saved or changed. An added file that fails for it says that
  the records are damaged, not the file (`phone_damage.not_added`). It's without a name where that's in the rows that say whose
  the profile is. Once a loss was noted, a value that can't be used counts too, as a table may have another's rows by then. It's
  looked for only then, in one place
  (`main.guard`); the answer has the profile's name and nothing of the record, and the log the route's pattern and the error's
  kind. A profile whose own row is lost, though the access to it is there, answers the same without a name; a number no profile
  has is 404. A full disk, a lock, too little memory and any other error stay a 500. The profile's own page, its export and its
  removal answer all the same.
- **Outside contact:** none; `net` refuses every connection, and only the import worker and the reading of documents' words start.
- **What's logged:** a refused request's event alone, without its path, host, origin or address (`main._audit`). What a
  start prints for a server's log, which names its folders, is left out, and a stop's words name no path
  (`phone.quiet_start`). A backup that fails logs its error's kind alone.
  An error is its kind and the engine's own files and lines it went through, `server/jobs.py:233`, with no path of the phone
  and no message (`tracebacks.places`).
- **Who a profile is:** `GET /api/me` gives each a mark of its own (`made`), one way from its random `profiles.uid`, so the app
  tells one renamed from another that has its number. It opens nothing.
- **What this doesn't cover:** code in the app's own process can set the mark; keeping other apps and people out of the
  phone app is the phone's job and the app's, not this mode's.
- **Tests:** `tests/test_phone_mode.py`, `tests/test_phone_key.py`, `tests/test_phone_backup.py`,
  `tests/test_phone_restore.py`, `tests/test_phone_meds.py`, `tests/test_phone_reader.py`,
  `tests/test_phone_schedule.py`, `tests/test_phone_timeline.py`, `tests/test_phone_labs.py`, `tests/test_phone_add.py`,
  `tests/test_phone_undo.py`, `tests/test_phone_review.py`, `tests/test_phone_file.py`, `tests/test_phone_overview.py`,
  `tests/test_phone_documents.py`, `tests/test_phone_type.py`, `tests/test_phone_more.py`,
  `tests/test_phone_steady.py`, `tests/test_phone_big.py`, `tests/test_phone_losses.py`, `tests/test_phone_words.py`, `tests/test_phone_keep.py`, `tests/test_phone_left.py`, `tests/test_phone_move.py`.

### The sharing port (#1339)
- **Input:** any request from the internet on `SHARING_PORT` (off by default; RISKY, asked first; applied at a
  restart), through a tunnel or reverse proxy in front, or directly with built-in HTTPS's certificate
  (`server/__main__.py:251` `sharing_listener`).
- **Who:** nobody signs in there. `Cookie` is stripped before the app and `Set-Cookie` from every answer
  (`sharing.Only`, `server/sharing.py:134`, `:138`), and `main._session` returns None in sharing mode
  (`server/main.py:806`): a token is the only credential, as on the app's port.
- **Routes:** deny by default. `route_policy.SHARING` holds three keys: `POST /api/share/view`, and `GET` and `HEAD
  /api/profiles/{pid}/calendar.ics` (`server/route_policy.py:352`). Pages: `share.html` and exactly the files it loads
  (`route_policy.pages("sharing")`, `server/route_policy.py:360`, kept equal to the page by a test), and `robots.txt`
  (`Disallow: /`, `server/sharing.py:27`). Everything else, sign-in, setup and `/api/healthz` included, is the share
  route's bare 404 (`server/sharing.py:145-147`; a profile id in a feed's address that isn't a whole number a profile
  could have is no address either): on an `/api/` path byte for byte a wrong token's, elsewhere the page
  refusal (`server/sharing.py:117-121`); a WebSocket is closed (`server/sharing.py:129-132`; uvicorn runs the port with
  `ws="none"`, `server/__main__.py:240`).
- **Marked for the internet (sharing-port 4):** of those routes, only a share link or calendar feed marked for the
  internet answers there (`share_links.internet`, `calendar_feeds.internet`: 0 for every one made before step SHR,
  false unless asked). Any other is answered, counted and logged as a wrong token, byte for byte, and its view or
  fetch touches nothing (`routes_share_links.view`, `routes_calendar.feed`, by `route_policy.on_sharing`). One is
  marked only while the port is in force and opens (`server_settings.sharing_address_in_force`), and given at its
  address then. A view there is logged with "via": "internet". A feed's events link back only to the public address
  (config.public_address(): the first https:// one, else the first, which may be a home-network one, owner's choice),
  never the sharing address or the address the request came to, else not at all (`calendar.build`).
- **Pages (sharing-port 5):** the marks are set from the pages only while the port is in force and opens (the listings'
  "sharing", slice 4's rule). A feed's mark is changed with a new address (rotate), and Get a new address of a marked
  feed while no port is on takes its mark off (`calendar-feed.js` sends "internet": false; true while one is on, refused
  if it no longer is), so a token the page gave out for the app's own address never starts answering on the sharing port.
  A link or feed left off the port isn't called home-network only: with a public address set it opens there too. Check now
  (General → Sharing port) is a link the admin opens in a new tab to the address's robots.txt: the page fetches nothing from another origin (the CSP's default-src 'self' would
  refuse it) and the server contacts nothing. The restart state's sharing_open is an admin's only
  (routes_settings.restart_state, Depends(admin)).
- **Two walls:** `sharing.Only` before any route (`server/sharing.py:150-165`), and `main.guard` behind it by the
  listener's mark (`route_policy.mode_of`, `server/main.py:626`, `:633`), each swept over every route by its own test.
- **Limits:** 120 requests a minute an address, every path counted (`sharing.Window`, `server/sharing.py:83`: fixed
  windows in memory, a salted hash per address, an IPv6 one by its /64, at most 10,000 addresses; counted at `:141`),
  then the share route's 429; the routes' own throttles (10 wrong tokens an address, 60 views a link, 30 fetches a
  feed: `server/share_links.py:131`, `server/calendar.py:76`); nginx's body caps (`https_guard.Limits`,
  `server/sharing.py:148`), and a body read whole before the route runs, as nginx reads one
  (`https_guard.whole_body`, `server/https_guard.py:66`, read in `Limits` at `:117-122`); `HeadInTime` and 1,024
  connections, as built-in HTTPS (`server/__main__.py:240-241`).
- **Forwarded addresses:** uvicorn believes none there (`proxy_headers=False`, `server/__main__.py:239`);
  `sharing.Peer` reads `X-Forwarded-For` only from a peer in `SHARING_TRUSTED_PROXIES` (never every address), from
  the right (`server/sharing.py:56-64`), then drops every `X-Forwarded-*` and `Forwarded` header (`:78-79`). With none
  named, everyone behind one tunnel shares its address's counts.
- **Host and cross-site checks:** the sharing address stands in for `PUBLIC_ORIGINS` (`main.sharing_origins`,
  `server/main.py:380`, given at `:628-629` and `:641`): another name is 400, unlogged in `Only`
  (`server/sharing.py:143`: any Host comes from the internet) and logged by `guard` if it ever got there
  (`server/main.py:629`); an Origin equal to the address passes the cross-site check, and its refusal there is 403
  with no security-log line either (`server/main.py:642`), as there's no session on that port for it to protect.
- **Headers:** nginx's on every answer (`https_guard.NginxHeaders`, `server/sharing.py:188`: no-store, the CSP,
  nosniff, framing, no referrer, `X-Robots-Tag: noindex, nofollow`); HSTS only with Built-in certificate and
  `HTTPS_HSTS` on (`server/sharing.py:189-190`).
- **What's kept:** no access log (`access_log=False`, `server/__main__.py:240`) and no line for a refused request
  above Debug (its method alone, `server/sharing.py:146`); a view's activity entry and the throttles' counts as on the
  app's port, with the address `Peer` names (`server/sharing.py:76-77`). The port's connections log to a logger of
  their own that answers only errors (`__main__.SHARING_LOG`, set in `HeadInTime` for the listener with no WebSocket, with the same quiet tracebacks), so
  an upgrade request or a request that doesn't parse leaves no line.
- **Start:** the listener opens once the app's start-up is done (`serve_once_started`, `server/__main__.py:276`,
  `:318-319`), and a start trying new settings is healthy only once it listens (`server/__main__.py:271-273`,
  `:323`); it isn't opened without its address, or with Built-in certificate and no certificate (the log says why,
  `server/__main__.py:260-266`). Demo mode refuses to start with a sharing port (`demo.check_sharing`,
  `server/demo.py:333`). The container image exposes `8444` (`docker/app.Dockerfile`), and every deployment template
  leaves it unpublished by default (`compose.yaml`, `compose.release.yaml` and CasaOS have no active `8444` mapping and
  keep theirs commented out under `app`; TrueNAS's is off by default; Unraid's template has none; checked by `deploy/check.py`).
- **Review:** met (4.1.1 deny by default, 4.1.3 least privilege, 11.1.4 anti-automation, 14.4 headers). One
  finding, fixed before it merged: a body cut short (less sent than its `Content-Length`, then the connection closed)
  reached the share route, which failed on it, so each such request from the internet was an error in the log and in
  the diagnostic report's recent errors; `https_guard.Limits` (#1964) now reads a small body whole first, here as on
  built-in HTTPS, and the route never runs without it (`server/https_guard.py:66` `whole_body`, at `:117-122`;
  `tests/test_sharing_port.py` `test_a_body_cut_short_reaches_nothing_and_is_logged_nowhere`).
- **Tests:** `tests/test_sharing_port.py` (classes `Table`, `Schema`, `Address`, `Configured`, `Listener`,
  `Marked`, `Internet`, `LinkBack`, `Making`, `PeerAddress`, `PerAddress`), `tests/test_server_settings.py`
  `SharingListener` and `SharingPort` (`test_i_the_page_is_told_the_address_in_force`), `tests/test_demo_mode.py`
  `SharingPortRefused`, `tests/test_calendar.py` `test_without_a_link_back_the_same_words_and_no_address`,
  `tests/browser_check.py` part `sharing` (`sharing_port_open_check`, `sharing_port_links_check`,
  `sharing_port_feed_check`, `sharing_port_refuses_check`).

### The firm rules, held by tests
- CONTRIBUTING's rules are checked, not only written: every route with its session dependency and least role
  (`tests/test_security_refresh.py` `Routes`), every text column encrypted or plain on purpose (`AtRest`), no inline
  script and the same CSP from nginx and the app (`tests/test_api.py`
  `test_api_answers_download_and_pages_run_no_inline_script`, and browser_check under the real CSP), and every request
  to another host through `server/net.py` (`tests/test_outside.py` `test_only_the_gateway_imports_network_modules`),
  with `tests/netguard.py` refusing at the socket any connection or lookup a test run makes to a host it didn't start,
  the app's own code going around the gateway even to a test server (`test_the_guard_catches_code_that_goes_around_the_gateway`,
  `test_the_guard_catches_the_app_going_around_the_gateway_even_to_a_test_server`).
- `tests/test_firm_rules.py` (#1341) reads the source: no markup from a string in `www/js` (`innerHTML`, `outerHTML`,
  `insertAdjacentHTML`, `document.write`, `srcdoc` and the like, by name or as a string), no `eval` or `Function`;
  in `server/` and `watch/`, by their syntax tree, XML parsed only by the hardened readers it lists, pickles read only
  by the sandbox's restricted unpickler, and no `shell=True`, `os.system`, `eval`, `exec` or YAML. Each rule has a
  line planted to make it fail. It can't see a name built as the code runs (`el["inner" + "HTML"]`); the CSP and
  the network guard hold some of that at run time. Tests: `test_no_markup_from_a_string_in_the_pages_scripts`,
  `test_xml_only_in_the_hardened_readers`, `test_pickles_only_through_the_sandboxs_unpickler`,
  `test_no_shell_no_code_from_strings_no_yaml`.

### Big records stay fast (#201) and the anonymiser (#34)
- Performance budgets change no access or storage. The anonymiser is out of scope (see the top of this document).
