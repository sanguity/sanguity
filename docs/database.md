# Database design

Sanguity keeps everything in one SQLite database, `DATA_DIR/sanguity.db`, plus files in the data folder that it
points at (documents, uploads, previews, watch summaries). The schema is built step by step from `SCHEMA` in
[`server/db.py`](../server/db.py): each step is a numbered version (`PRAGMA user_version`), applied once at start-up,
so an older install upgrades itself. This page describes **schema version 78**. When you add a step, update the
diagrams here too.

Two things hold everywhere:

- **Health information is encrypted.** Every column that holds records, document names or secrets is encrypted with
  the data key (`crypto.enc`, AES-256-GCM), marked 🔒 below. Only ids, links between rows, timestamps, states and
  counts are plain. Where a value must be found without decrypting every row, a keyed hash (HMAC) of it is stored
  beside it (`key_hash`, `target`).
- **Everything belongs to a profile, and goes with it.** Deleting a profile removes its records, imports, uploads,
  jobs, edits, same-result links, journal entries, settings, memberships and activity by `ON DELETE CASCADE`. Records also belong to the import that brought them
  in, so undoing an import removes exactly its rows.

## Accounts and access

People sign in as **users**. A **profile** is a person whose health is tracked. **Memberships** link the two with a
role (owner, editor or viewer), so one account can look after several profiles and one profile can be shared.

```mermaid
erDiagram
    users ||--o{ memberships : "has roles through"
    profiles ||--o{ memberships : "is shared through"
    users ||--o{ sessions : "signs in with"
    users ||--o{ devices : "is known on"
    users ||--o{ passkeys : "has"
    users ||--o{ recovery_codes : "has"
    users ||--o{ oidc_identities : "is linked to"
    users |o--o{ signin_failures : "failed sign-ins for"
    profiles |o--o{ activity : "logs"
    users |o--o{ activity : "did"

    users {
        int id PK
        text username "unique, case-insensitive"
        text pw_hash "Argon2id, peppered"
        int is_admin
        int disabled
        int must_change_pw
        int pw_short "shorter than the one-factor minimum"
        int temp_pw_expires "one-time password's expiry"
        text totp_secret "🔒 authenticator app"
        text totp_pending "🔒 being set up"
        int totp_last_step "no code reuse"
        int totp_fails "wrong codes since the last right one: 100 stops them (#928)"
        text webauthn_handle "passkeys' user handle"
        int created
    }
    profiles {
        int id PK
        text name
        int created
        int linked_build "follows the setup build"
        any build_mtime "which build was loaded"
        text watch_file "the watch summary it shows"
        int records_rev "bumped on every change to its records"
        int settings_seeded "its first settings are in (see Settings)"
        text uid UK "its own identity, for a restore (#1189)"
    }
    memberships {
        int user_id PK, FK
        int profile_id PK, FK
        text role "owner | editor | viewer"
    }
    sessions {
        int id PK
        text token_hash "SHA-256 of the cookie"
        int user_id FK
        int created
        int last_seen
        int expires
        int verified_at "last proof it was them"
        text ip
        text agent
        text device_hash "SHA-256 of sg_device"
    }
    devices {
        text token_hash PK "browsers that signed in before"
        int user_id PK, FK
        int created
        int last_seen
    }
    passkeys {
        int id PK
        int user_id FK
        text credential_id "unique"
        blob public_key "public, so plain"
        int sign_count
        text rp_id
        text name
        text transports
        int created
        int last_used
    }
    oidc_identities {
        int id PK
        text issuer "the sign-in provider's, without a trailing slash"
        text subject "the ID token's sub; unique with issuer"
        int user_id FK "the account it is linked to"
        text name "🔒 the name the provider gave, to show"
        int created
        int last_used
        int linked_by FK "the admin who linked it by its subject"
    }
    recovery_codes {
        int user_id PK, FK
        text code_hash PK
        int used_at
    }
    signin_failures {
        int at
        text ip
        int user_id FK "only when the name was a real account"
        text step
    }
    activity {
        int id PK
        int at
        int profile_id FK "NULL: an account event"
        int actor_id FK
        text actor "the username then"
        text action
        text detail "🔒 JSON"
        text item "what a view was of"
        text ip
        int session_id
    }
```

`meta` (`k`, `v`) holds install-wide values: the pepper for password hashes (encrypted), the setup code's hash, and
one-off migration markers. In public demo mode (#1176) `demo_visitor` and `demo_owner` name the two built-in
accounts (`server/demo.py`), neither of which can sign in. `demo_built` holds the day the demo's records end on (the generator's `--end`), which demo mode's nightly reset (`server/demo_reset.py`) compares with today. `phone_person` is the id of phone mode's built-in account (`server/phone.py`), and `phone.saved`, plain, is JSON `{"at", "revs", "held", "lacks"}`: when the phone app's last saved backup was made, and then each profile's `records_rev` and a SHA-256 of its rows as they're stored, by which anything newer is told, and what that backup lacked, in words (`server/phone_backup.py`); `phone.password`, sealed, is the password for its backups, with no row while there's none. One that can't be read stays as it is, and stops a backup, not the start. `phone_folder`, plain, is a JSON list: phone mode's data folder at its last start, by its real path and, where that's another, the one it's set by; when the folder is elsewhere the start rewrites the full paths in it, `documents.path` and `profiles.watch_file` (`phone.follow_folder`). `phone_adding:<upload>`, plain, is the profile's id, there from the moment the phone app starts adding files until their import is queued: a start clears the upload of one still there (`phone_add.sweep`). `phone.zone`, plain, is JSON `{"year", "offsets"}`: the phone's clock against UTC over that year as of the last opening, by which another time zone is told (`server/phone_more.py`). `phone.sealed`, plain, is the schema version whose steps' plain fields a phone's start has sealed; at every other start one that isn't sealed is damaged, and is left (`atrest.seal_everything`). `phone.lost`, plain, is JSON `{"tables", "unsure"}`: by profile id, the tables that had lost rows an index still had when a phone's start made it again, and the profiles that may have lost others, for the export to say (`phone_damage.note`); with `person` (`new`, then `said` once the app has said it) where a profile itself may be lost, and `others`, the tables that are no profile's (`users` too, where the person's own row was lost and made again). While it's there nothing is deleted by what the database says (`phone.may_clear`). `phone.copies`, plain, is `1` while the copies made before an update still have a profile that was removed (`phone_damage.clear_copies`). Schema version 40 (#899) adds one, `labitem_keys`: the lab events a connected source saved
before #885 have no `keys` (each row's own record), which the rows and results don't say and which are encrypted, so
`sync.backfill_keys` gives them theirs at start-up from the connection's store of what it has read, then clears it;
a pull gives those of the days it reads theirs as it goes (`sync._give_keys`, #909). Schema version 39 sets
`profiles.uncounted` on a database in use before it (#1215): it gave profile ids out uncounted, so its next start
takes profiles/' numbered folders as its own, once (`profiles.check_folders`), then clears it. `labNicknames.kept`
(#1333, no schema step) marks `settings.keep_record_names` done: once, at start-up, each stored `labNicknames` map
lacking one of the six names the default named before #1332 gets `{name: name}` for it (see
[Settings](#settings-per-profile-per-user-or-per-install)); a backup from before has no marker, so a restore of one
is filled at its next start. `python -m server.manage` runs it too, before any command that checks the key, so a map
a command stores in today's terms (`manage import` of an export made now, before the app's first start) is never
filled after it. Schema version 65 (DOC-2, #1401) sets `keydocs_moved`: once, at start-up (and before a `manage` command
that checks the key), each profile's `keyDocs` setting is moved into the documents' catalogue
(`doccat.move_keydocs`, see **doc_catalog** under [Records and imports](#records-and-imports)), then it's cleared; a profile whose marks can't
be moved keeps them in its setting, named in the log by number. Two marks of one file with different legal kinds: the first record's is kept as the document's, and the other is added to the document's note ("Also marked as ...") where the note has room; the log says by number that one was put in a note.
`ready_for_0.5.0` (no schema step, `server/ready.py`) says whether the start-up repairs have finished, for 0.5.0, which
opens this database without doing them. Plain JSON, names of repairs and counts only: `schema`, `by` (the version that
wrote it), `owed` (the repairs still to do), `left` (what each one tried and left as it was, and phone upload secrets whose row can't be read) and `background` (documents
without their hash yet). Each start removes the row before its first repair and writes it after the last, and a restore
removes it. The install is ready when `schema` is the database's version, `by` is 0.4.2 or later, `owed` is empty, and no `restore-under-way.json` is in the data folder.

**oidc_identities** (schema version 49, #1109) links an account to its identity at the install's sign-in provider,
found by (issuer, subject); none is made automatically.

## Records and imports

Records come in as **imports**: the setup build, an export loaded with `server.manage import`, an upload from the
browser, or results typed in. A browser upload is stored as raw files (**uploads**, **upload_files**), read by a
background **job** that stops at a preview, and saved as one import once confirmed; one no job reads (a file sent for a
record typed in that was never saved) goes a day on, unless it's an export's put back by `server.manage import`
(`put_back`, schema version 43, #944), kept until that import is undone (#1533: then those nothing else uses go). Only
its own go (#1729): `put_back` is 2 while the export that put it back is the profile's loaded one, and 1 once another
dataset is loaded (which replaced its records) or for one put back before, whose load can't be told.
When a read ends, the PDFs and pictures at an upload's top level that no importer read are copied into an upload of
their own, the job's **aside** (schema version 66, #1863), to be added as documents; it's dropped when the review is
cancelled, and otherwise goes like any upload no job read, a day on, once its review is over.
An import's **events** (visits, stays, lab draws, documents, claims…), lab **series** and their **results**, and its
**documents** all point back to it. **Edits** (corrections) belong to the profile instead, keyed by a hash of each event's source key, so they
survive re-imports and undo; only those an uploaded Sanguity export's import brought go with its Undo, while they're still as it left
them (`server/brought.py`; the import notes them in `imports.note`). So do **same_results**: the person's decision that a lab result from one source is the
same as one from another (shown once, with both sources) or not (no longer flagged), found by both results' point
keys (`server/crossmatch.py`, #96). Records typed in have no job, so the import itself names the account that typed
them in (`created_by`, schema version 35, #325), for the import history; it's NULL for every other origin. An
import's id is never used again (`AUTOINCREMENT`, schema version 37, #512): undone, it keeps its id in **import_undos**,
and the page still finds it by that id (Import history, a toast's Undo), so the next import gets a new one. The steps
run with foreign keys off, as SQLite says to make a table again that others point at, and each is checked before it
commits (`db.upgrade`). A document's **sha** (schema version 64, DOC-1, #1400) is an HMAC of its stored bytes keyed from
the pepper (`server/doc_sha.py`), so the same file added again is found within its profile, while the hash alone says
nothing of the file and survives a key rotation; NULL until worked out, empty when its file couldn't be read.
**look_marks** (schema version 72, LOOK-1, #1671, `server/lookmarks.py`) hold Waiting for you's answers: a date that
can't be right said to be right ("The date is right"; nothing in the record changes); or two records of one appointment
from two imports said not to be the same ("Not the same", `not_same_visit`, needs-a-look 3: one row, found by both
records' keys in either order); or a payment said not to have paid part of a claim's share ("Not this claim", kept the same way by
the payment's key and the claim's, which the matching on Costs heeds). Like edits they belong to the
profile and find what they answer by a keyed hash (`target`): a record by its key (`edits.key_of`), a lab result by its
point key (`crossmatch.point_key`), so an answer is kept through a re-import, an import's Undo and Export everything,
and moves with the record's edits when its key does (a rebuild of the setup build). A day of lab results is answered
result by result, a row each, all of one answer with one batch (in `value`, encrypted, with the key, the item as it was
listed and who answered); Undo and Ask again take the whole batch, and a result added to that day later is asked about
on its own. **csv_maps** (the same step, `server/csvmap.py`; read from needs-a-look 7 on, #1383) are a lab
spreadsheet's columns matched by hand, found by a keyed hash of its header row evened out (`lookup`: letters in any
script kept), the header row and columns encrypted (`mapping`); a file is read with them only when its header row is
exactly the one kept. One an import's review made notes the import
(`import_id`, not a reference: import ids are never given again) and is forgotten with its Undo, unless another import
was read with it since (`used`, a time). The step also made **edits** again with `result_day` in its action CHECK
(used by `edits.add_result_day_batch` to move a lab result's day, #1671), every row and id copied and its
`sqlite_sequence` count carried over, so no id is given again (#588).

**unit_choices** (schema version 77, LOOK-2, #1648, `server/unitchoices.py`) are a person's choice for a test's results
in a unit Sanguity can't convert to its chart's: kept apart, or the same unit written another way (charted with it by a
factor of 1, nothing converted). Found by a keyed hash (`lookup`) of the test (its LOINC code, else its name) and the
unit's comparable form, so it applies to later imports; the test, unit, choice and who are encrypted (`value`). Saved
again, changed in place (`changed`, `changed_by`). One an import's review made (needs-a-look 5) notes the import and is
forgotten with its Undo unless used since (`used`). An import's review asks before it's saved (needs-a-look 5): its picks
wait in `jobs.units` (schema version 78, LOOK-3, sealed) until the save writes them, noting the import. A choice moves the records' revision: the records are named and
joined by it.

No id that a page, a file or another table holds is given again either (`AUTOINCREMENT`, schema version 39, #588):
accounts, profiles, sessions, passkeys, uploads, jobs, events, series, edits, lab-name matches, connected sources and
connections, their left-out attachments, same-result links, calendar feeds, journal entries and their photos, share
links, medication reminders and doses. Without it the newest row's id, once deleted, went to the next row made: a
page loaded before an undo hid or renamed the record the next import brought, a stale page's save or delete changed
another journal entry, dose, reminder or edit, and the next sign-in after one signed out had its views taken as
logged already (`activity.once` also matches the account now). Version 39 made those tables again as version 37 made
imports, each count starting after the highest id it has had (a signed-out session the activity log names included).
A profile's id is its watch receiver slot, so a deleted profile's phone data showed in the next profile given its
id: the receiver is now asked to delete the slot (`watch_keys.forget`, `"deleted"` in the receiver's secrets file),
and a new profile's id also skips any a slot or folder left on disk is named by (`profiles.create_profile`).
survive re-imports and undo. So do **journal** entries (#49, `server/journal.py`): notes, symptoms and side effects
the people using the profile write themselves. They aren't records from anywhere, so no import owns them; the
records the page loads list them as `journal`, and an export carries them in its `data.json`. Since #161 an entry
can also be a day's mood and energy, say where on the body (region ids of the outline the page draws), name the symptom
group it was logged with (the groups themselves are the sealed profile setting `journal.groups`), and list photos:
**journal_photos** (schema version 32, `server/journal_photos.py`) has one row a photo, pointing at its entry (NULL
while the entry isn't saved yet), with only its random file name in `profiles/<id>/journal/`, its type and size; the
picture is sealed there with its metadata (GPS location, camera, time taken) taken out, and what it shows is in the
entry's encrypted body. Deleting the entry deletes its photos; an export carries them in `journal/photos/`. Since #1139 a
photo can be of a named spot (a mole, a rash, a wound, looked at over time): **journal_spots** (schema version 50) has
the profile's spots, each name encrypted, and `journal_photos.spot_id` says which one a photo is of; a spot no photo is
of goes, and an export carries each photo's spot by name. **insurance_plans** (schema version 55, #1137,
`server/insurance.py`) are a profile's health plans: the body (plan name, member ID, group number, phone numbers) is
encrypted, and each side's card photo is a sealed file in `profiles/<id>/insurance/` under a random name, cleaned as a
journal photo is; an export carries them as `insurance` in `data.json` and `insurance/<id>-<side>.<ext>`. The medication
timeline (#50, `server/medications.py`) is worked out from the `med` and `rx` events each time the records are put
together and listed as `medications`; it has no table and is never stored from an import. Nor is `labNames` (#1332),
Sanguity's names for the profile's labs (`lab-aliases.json`'s `display`, `importers.common.lab_names`), worked out
from the records each time they're put together. **med_reminders** (schema version 33, #162,
`server/med_reminders.py`) are the lines of a medication's schedule (#1094; version 47 made each
reminder one): like journal entries they belong to the profile and find their medication by its grouping key, so undo
keeps them; the body (the medication, times with the amount at each, days, from, until, time zone, As needed) is
encrypted, `remind` (`active` before version 47) says whether its Remind me puts it in the calendar feed. **med_doses** (the same
step, #235, `server/med_log.py`) is the medication log: doses logged as taken, taken late or skipped, the profile's
like the journal; the body (the medication, when, what happened, a note, the scheduled time, the amount, #1095, and the time zone its time is in) is encrypted, and the
records list them as `doses`. A phone's doses are watch data (`med_doses` in the receiver's summary), not rows here.
**med_supply** (schema version 70, SUP, #1667, `server/med_supply.py`) holds each medication's supply settings for
refill running low: one row per medication, found by its grouping key inside the body as reminders are, so a rename
takes it along (the medication it joins keeps its own) and undo keeps it. The body (the medication, its usual days'
supply and quantity, the person's counts of what's left, the days before the end to say it's running low, Remind me,
and whether it's counted at all) is encrypted; who set it and when are plain, and the records list them as `supply`.
The profile's days before is the setting `meds.refillLead` (sealed); an export carries the rows as `supply`.
**med_entries** (schema version 46, #1091, `server/medications.py`) are a profile's own medications and its changes to
those of the records: an own one has a key of its own ("own:" and a random word), a change finds its medication by the
grouping key, as reminders do, keeping only what differs from the records, or that it's hidden (#1093); the body is
encrypted, and the records list them in `medications` (and the hidden ones as `hiddenMeds`). **family_entries**
(schema version 53, #1134, `server/family.py`) are a profile's own family history entries (a relative and their
conditions, its key "own:" and a random word) and its hiding of entries of the records' (by source key, so a later pull
doesn't bring one back); the body is encrypted, and the records list them in `familyHistory` (the hidden ones as
`hiddenFamily`). **followups** (schema version 56, #1138, `server/followups.py`) are the person's own follow-ups from a
visit: the body (its words, date, the record it's about, whether it's done and whether the calendar feed shows its
words) is encrypted, and the records list them as `followups`. **records_requests** (schema version 57, #1133,
`server/rec_requests.py`) are the person's requests for their own records: the body (who it went to, when and how, the
rule its response date is counted by, the records and format wanted, its status) is encrypted, `import_id` is the import
its records came in (NULL again when that import is undone), and the records list them as `requests`, their dates
worked out. **document_text** (schema version 58, #1129, `server/ocr.py`) is a document's text, read by text recognition
or taken from a PDF's own, kept only for finding the document: one row per document read or being read, its state (on a phone, in `why`, how many of its
pages couldn't all be read, `unread:2`, and in `body` while it's still being read, the pages so far and the hash of the file they're of), pages and languages plain and the text in `body`, encrypted; deleting the document deletes it. **doc_catalog** (schema version
65, DOC-2, #1401) is the documents' catalogue: one row per catalogued document, holding what the person said about it
(its Kind, From, tags, a note, where the paper is kept and whether it's filed or waits in the Inbox) in `body`,
encrypted JSON, with the record's key encrypted beside it. Like cost marks it belongs to the profile and finds its
document by a keyed hash of its record's key (`key_hash`), so a re-pull or an undo and redo keeps it, and a row whose
record is gone stays, unapplied. A document added on the Documents page gets its row at once, Kind Other and not
filed (it waits in the Inbox); deleting it there takes the row. **doc_tags** (the same version) are a profile's document tags: the name encrypted, the
colour an index into the tag set (0-11). **doc_links** (the same version; documents 3b, #1766, `server/doccat.py`) link
a document to the records it's about: keyed hashes of both (`doc_hash`, the catalogue's `key_hash` of the document's
first record's key; `rec_hash`, `doccat.rec_hash` of the record's reference: an event's key, or the type and id of a
bill, plan year, follow-up, records request, medication of the person's own or journal entry), the pair in `body`,
encrypted, and `state` (`linked`, a person's link, or `unlinked` to hide a link Sanguity made from the records, which
are worked out, never stored). A re-pull keeps them (both hashes follow keys, not ids), and a rebuild or re-key moves
both its sides with the corrections, `doccat.move_keys`; a person's Remove of an own
record or a document's Delete takes its rows, an import undone keeps them. Export everything carries them
(`docLinks`), and loading it puts them back, an own record's onto the row written for it (one whose record the export
doesn't bring is dropped and counted). The step also sets the `meta` marker `keydocs_moved`: the Key
documents' move from the `keyDocs` setting into the catalogue is still to run at start-up (see `meta` above).
**doc_rules** (schema version 74, DOC-3, #1402, `server/docrules.py`) are a profile's document rules, in the order they
run (`position`, the lowest first), each one's `body` encrypted JSON: what it looks for (`match`: any of its words, all
of them or a phrase; `field`: the text, the file name or either; `words`) and what it does (`tags`, the ids of the
profile's document tags; `kind`; `from`), and whether it's `on`. What a rule set on a document is recorded in that
document's catalogue row (`ruled`, inside the encrypted body), so a rule never changes what a person set; a suggestion
from a document's text (its date, From and title, for one added on Documents) is kept there too (`suggest`).
`documents.rules_run` (the same version) is whether the rules, and for one added on Documents the suggestions from its
text, have run on a document: 0 not yet, 1 on its name with its text still to be read, 2 done; the text-recognition
thread runs them (`docrules.step`). The step marks every document already here done but those added on Documents, so
those waiting in the Inbox get suggestions. Rules go with the profile; Export everything carries them (`docRules`). An import's
**name** (schema version 25, #38) is what the person renamed it to, encrypted; the records call it by that wherever
they say where a record came from, and NULL means the importer's label. **cost_marks** (schema version 27, #55,
`server/oop.py`) hold what a person said about an out-of-pocket amount on the Costs tab: a payment or a claim's share
tagged HSA or FSA, a payment matched to a claim (or to none), two look-alike payments said to be two. Like edits they
belong to the profile and find their payment or claim by a keyed hash of its key. (Versions 26 and 27 belong to work
landing alongside.) **cost_plans** (schema version 51, #1127) and **cost_bills** (schema version 52, #1128,
`server/costplan.py`) are a profile's plan years and a provider's bills typed in on Costs: the body (a plan year's
dates and amounts; a bill's date of service, provider, amount, due date and the claim and file it's lined up with) is
encrypted, who typed or changed it and when plain, as `med_entries`'. **claim_appeals** (schema version 75, #1673,
`server/appeals.py`) holds a profile's appeals of its claims and disputes of its bills (claim appeals 3), one row a
level: the body (the claim's key, or a dispute's bill's id, kept when the bill is removed; the rule, level, status,
care, dates, amount in question, the plan's reference, the person's note, and who chose to show its words in their own
calendar feed, #1194) is encrypted; who added or changed it and when, plain. The records list
them as `appeals`; a rebuild of the setup build or a re-key that
moves a claim's key moves its appeals' with its corrections. **notify_topics** (schema version 54, #1130, `server/notify.py`) is each person's own topic on the
install's notification server (random, encrypted), with `renewed` (schema version 63, #1558): when it was made new
along with another change rather than by Make a new topic (a password change or reset, a recovery code's sign-in,
signing out other devices, another server), for their Notifications card to say
so until its address is copied or a test reaches it; **notify_optins** are each person's notifications turned on, per
profile they can see and per kind (`results`: someone else's import brought new records, #1670; `doses`; `refills`, and `refills_named`, Say which medication, only beside `refills`), deleted when they're no longer a member of the profile or their account is
disabled, so sharing it again or enabling the account doesn't bring them back (#1571); **notify_sent** is each notification made, once per person,
keyed by what it's for (an import, the moment of a profile's dose: two lines at 08:00 in two time zones are two, or a medication's supply running low: a keyed hash of its key and its end day, never its name, kept until that end has long passed) and whose, with its state, tries and next try. A running-low one that failed is queued again the next day, and one dropped before it went at the next look, while the medication is still running low (#1667); one sent never is. A person's `results` notification for a profile isn't made within 10 minutes of their last one still to send or sent (`notify.RESULTS_QUIET`, #1670).
None holds a message: what's sent is made as it's sent, from the kind and the profile's name alone. **latest_seen** (schema version 60, #1259, `server/latest_seen.py`) is each person's marker on each profile they can see: the newest
import they'd been shown when they last left Labs → Latest, and when. A lab result is new to them when its import is newer
and they didn't type it in (`imports.created_by`). A restore keeps today's markers, as it keeps today's access; a marker goes when its person's access to the profile ends.
**news_seen** (schema version 71, NEWS, #1670, `server/whats_new.py`) is each person's marker of What's new since the last import on each profile they can see: the newest import they'd been shown when they last said Done, and when. An import is new to them when its id is greater and someone else brought it (not typed in by them, not uploaded, saved or pulled by them), it brought records, and it isn't the setup build's rebuild; one that brought only menstrual cycle records is new to owners and editors, never to a viewer. Each membership starts at its profile's newest import (this step, and every share, hand-over or new profile after it), so nothing already there is new. The demo profile added at setup or in Settings starts its adder's marker at the demo's own import (`demo.add`, whats-new 2). A restore keeps today's markers, as it keeps today's access; a marker goes when its person's access to the profile ends, and with the profile or the account. Not in Export everything: it is the person's, not the records'.

```mermaid
erDiagram
    profiles ||--o{ imports : "has"
    imports ||--o{ events : "brought"
    imports ||--o{ series : "brought"
    series ||--o{ results : "holds"
    imports |o--o{ documents : "links"
    profiles ||--o{ uploads : "has"
    uploads ||--o{ upload_files : "holds"
    uploads ||--o{ jobs : "is imported by"
    uploads |o--o{ jobs : "set aside by"
    jobs |o--o| imports : "saved as"
    profiles ||--o{ import_undos : "remembers"
    profiles ||--o{ edits : "has"
    events }o..o{ edits : "matched by key hash"
    profiles ||--o{ same_results : "has"
    results }o..o{ same_results : "matched by point key"
    profiles ||--o{ journal : "has"
    journal ||--o{ journal_photos : "shows"
    profiles ||--o{ journal_spots : "has"
    journal_spots ||--o{ journal_photos : "of"
    profiles ||--o{ med_reminders : "has"
    profiles ||--o{ med_doses : "has"
    profiles ||--o{ med_entries : "has"
    profiles ||--o{ med_supply : "has"
    profiles ||--o{ family_entries : "has"
    profiles ||--o{ followups : "has"
    profiles ||--o{ records_requests : "has"
    imports |o--o{ records_requests : "brought"
    profiles ||--o{ claim_appeals : "has"
    profiles ||--o{ cost_marks : "has"
    documents ||--o| document_text : "is read into"
    profiles ||--o{ doc_catalog : "catalogues its documents in"
    events }o..o| doc_catalog : "the first record's, by key hash"
    profiles ||--o{ doc_tags : "has"
    doc_catalog }o..o{ doc_tags : "tags by id, in its body"
    profiles ||--o{ doc_rules : "has"
    doc_rules }o..o{ doc_tags : "adds by id, in its body"
    profiles ||--o{ doc_links : "has"
    profiles ||--o{ look_marks : "has"
    events }o..o{ look_marks : "matched by key hash"
    results }o..o{ look_marks : "matched by point key"
    profiles ||--o{ csv_maps : "has"
    profiles ||--o{ unit_choices : "has"

    profiles {
        int id PK
        int records_rev
    }
    imports {
        int id PK "never used again (#512)"
        int profile_id FK
        int at
        text origin "build | dataset | upload | manual"
        text format "the importer that read it"
        int synced "last sync of a live connection (#91), else NULL"
        text meta "🔒 JSON: source, built, problems, upcoming visits, payments..."
        text name "🔒 what the person calls it (#38), else NULL"
        text note "🔒 JSON: what a sync or a typed-in save did, for the history; in phone mode, what an upload wrote besides its records, for its undo; else NULL"
        int created_by FK "the account that typed it in (#325), else NULL"
    }
    events {
        int id PK "the id the page sees"
        int profile_id FK
        int import_id FK
        text body "🔒 JSON: time, kind, title, source key..."
        text detail "🔒 JSON: what the drawer shows"
        text cost "🔒 JSON: its Costs row"
        int cost_seq "order on the Costs tab"
        text key_hash "HMAC of the source key"
    }
    series {
        int id PK
        int profile_id FK
        int import_id FK
        text body "🔒 JSON: name, unit, panel, LOINC"
        text key_hash "HMAC of the source key"
    }
    results {
        int id PK
        int profile_id FK
        int import_id FK
        int series_id FK
        text body "🔒 JSON: time, value, range, flag"
    }
    documents {
        text id PK "random, can't be guessed"
        int profile_id FK
        int import_id FK
        text path "🔒 file it serves"
        text ext
        text sha "keyed hash of its stored bytes (DOC-1, #1400)"
        int rules_run "0, 1 or 2: the document rules run (DOC-3, #1402)"
    }
    uploads {
        int id PK
        int profile_id FK
        int created_by FK
        int created
        text state "receiving | ready | discarded"
        int put_back "an export's, put back: kept though no job reads it (#944); 2 while its export is the loaded one (#1729)"
        int files
        int bytes
        text manifest "🔒 JSON: stored name, path, size"
    }
    upload_files {
        int upload_id PK, FK
        text name PK
        text file "random name on disk"
        text path "🔒 path in the upload"
        int bytes
    }
    jobs {
        int id PK
        int profile_id FK
        int upload_id FK
        int created_by FK
        int confirmed_by FK
        text state "queued | running | preview | done | failed | discarded"
        text stage "detecting | parsing | saving"
        text importer
        text message "🔒"
        text warnings "🔒 JSON"
        text summary "🔒 JSON: counts, duplicates, range"
        text keep "duplicates saved anyway"
        text labs "🔒 JSON: lab-name matches chosen at the preview"
        text units "🔒 JSON: unit questions answered at the preview (#1648)"
        text same "possible matches confirmed as the same result"
        int import_id FK
        int aside FK "the upload set aside (#1863)"
        int created
        int started
        int finished
    }
    import_undos {
        int id PK
        int profile_id FK
        int import_id "gone, so not a reference; no other import has it"
        int at
        int by_id FK
        text by_name
        text entry "🔒 JSON: what the history showed"
    }
    edits {
        int id PK
        int profile_id FK
        text target "HMAC of the event's key"
        text target_key "🔒 the key"
        text action "hide | rename | date | not_stay | merge | kind | kind_rule | result_day"
        text other "merge: the other event's HMAC"
        text other_key "🔒"
        text value "🔒 JSON"
        int created_by FK
        int at
    }
    same_results {
        int id PK
        int profile_id FK
        text pair "HMAC of both point keys"
        text a_key "🔒 one result's point key"
        text b_key "🔒 the other's"
        int same "1 same result, 0 not the same"
        text value "🔒 JSON: both sides when decided"
        int created_by FK
        int at
    journal {
        int id PK
        int profile_id FK
        text body "🔒 JSON: kind (note | symptom | side_effect | mood), date, what, severity 0-10, note, medication, where, group, photos (id, what it shows), mood, energy"
        int created_by FK
        text created_name "the username then"
        int created
        int changed_by FK
        text changed_name
        int changed
    }
    journal_photos {
        int id PK
        int profile_id FK
        int entry_id FK "NULL until its entry is saved"
        text file "random name of the sealed picture in profiles/<id>/journal/"
        text type "jpeg | png | webp"
        int bytes
        int created
        int created_by FK
        int spot_id FK "the spot it's of, or NULL"
    }
    journal_spots {
        int id PK
        int profile_id FK
        text name "encrypted"
        int created
        int created_by FK
    }
    med_reminders {
        int id PK
        int profile_id FK
        text body "🔒 JSON: medication key and name, times and amounts, days, from, until, time zone, as needed"
        int remind "Remind me: 1 in the calendar feed, 0 not"
        int created_by FK
        text created_name "the username then"
        int created
        int changed_by FK
        text changed_name
        int changed
    }
    med_doses {
        int id PK
        int profile_id FK
        text body "🔒 JSON: medication key and name, time, taken | late | skipped, note, scheduled time, amount and unit"
        int created_by FK
        text created_name "the username then"
        int created
        int changed_by FK
        text changed_name
        int changed
    }
    med_supply {
        int id PK
        int profile_id FK
        text body "🔒 JSON: medication key and name, usual days and quantity, counts left, days before the end, remind, off"
        int created_by FK
        text created_name "the username then"
        int created
        int changed_by FK
        text changed_name
        int changed
    }
    med_entries {
        int id PK
        int profile_id FK
        text body "🔒 JSON: key, own, name, strength, dose, route, start, stop, status, prescriber, note, hidden"
        int created_by FK
        text created_name "the username then"
        int created
        int changed_by FK
        text changed_name
        int changed
    }
    family_entries {
        int id PK
        int profile_id FK
        text body "🔒 JSON: key, own, relation, name, conditions, deceased, deathAge, note; or key, hidden"
        int created_by FK
        text created_name "the username then"
        int created
        int changed_by FK
        text changed_name
        int changed
    }
    cost_marks {
        int id PK
        int profile_id FK
        text target "HMAC of the payment's or claim's key"
        text target_key "🔒 the key"
        text value "🔒 JSON: hsa, claim, same"
        int created_by FK
        int at
    }
    look_marks {
        int id PK "never given again"
        int profile_id FK
        text kind "date_ok | not_same_visit"
        text target "HMAC of the record's key or the result's point key"
        text value "🔒 JSON: the key, batch, title, day, why, import's label, by"
        int created
        int created_by FK
    }
    csv_maps {
        int id PK "never given again"
        int profile_id FK
        text lookup "HMAC of the header row evened out"
        text mapping "🔒 JSON: headers, columns, by"
        int import_id "the import whose review made it, else NULL; not a reference"
        int used "when another import was read with it, else 0"
        int created
        int created_by FK
    }
    unit_choices {
        int id PK "never given again"
        int profile_id FK
        text lookup "HMAC of the test and the unit's form"
        text value "🔒 JSON: test, unit, loinc, choice, to_unit, by"
        int import_id "the import whose review made it, else NULL; not a reference"
        int used "when another import was read with it, else 0"
        int created
        int created_by FK
        int changed
        int changed_by FK
    }
    document_text {
        text doc_id PK "its document"
        text state "the read's"
        text body "🔒 the text"
    }
    doc_catalog {
        int id PK
        int profile_id FK
        text key_hash "keyed hash of its first record's key"
        text key "🔒 the key"
        text body "🔒 JSON: kind, keyKind, from, tags, note, kept, filed, ruled, suggest"
    }
    doc_tags {
        int id PK "never another tag's; an Undo brings it back"
        int profile_id FK
        text name "🔒"
        int colour "0-11"
    }
    doc_rules {
        int id PK
        int profile_id FK
        int position "the order they run in"
        text body "🔒 JSON: match, field, words, tags, kind, from, on"
    }
    doc_links {
        int id PK
        int profile_id FK
        text doc_hash "keyed hash of the document's key"
        text rec_hash "keyed hash of the record's"
        text body "🔒 JSON: the pair"
        text state "linked | unlinked"
    }
```

A **point key** is what identifies a lab result across re-imports, as the preview identifies one: the series' source
key (or, without one, its name), the unit, the time and the value as reported. `pair` is
`HMAC(pepper, "sanguity same result\0" + both keys, sorted)`, so a pair is found, and the page refers to it, without
decrypting anything; it is unique per profile, and a second decision on a pair replaces the first. When the records
are put together, a "same result" whose two results are both there shows once (the older import's), with the other's
source listed; when either import is undone the decision stays, unapplied, until it comes back.

## Lab-name matches (a profile's own, or an admin's for every profile)

When an import's preview finds a lab name that `lab-aliases.json` doesn't know, the person importing matches it to
an existing series the review offers, or a test that list knows, or keeps it as its own (`server/labmap.py`). The
choice is remembered in **labmaps** as that profile's own (`profile_id`, schema version 41, #927) and applied to that
profile's later imports, pulls and results typed in only; a match an admin made before is for every profile
(`profile_id` NULL), and a profile's own is used before it. Rows are looked up by a keyed hash of the importer, the
name as reported, its unit and LOINC code, and the profile for a profile's own; the name and the series it goes to are
encrypted. Only admins can change or remove one, but for undoing the import whose review made it (`import_id`, schema
version 36, #500): that forgets it, unless another import has been saved with it since (`used`) or an admin has
changed it. Deleting a profile forgets its own (#591, #927). This also holds the matches an import's unit question made
(#1648: a test in two units within one import charted together or kept apart, another test chosen), undone with that
import the same way. A name a choice was remembered for that a later
`lab-aliases.json` makes a spelling of a listed lab, or gives a LOINC code, is still read as reported by that profile's
imports, so the choice still applies (#1337). At the upgrade to version 41 a review's match became its
import's profile's (keyed with it at the next start), an admin's stayed for every profile, and one whose import was
gone was left for every profile but to check, unless #546's rule would make it.

A profile's re-filing of results under another test (Profile → Labs and ranges → Lab name matches, and Labs' Same test
as…, #1097) is a row of **labmap_changes** (schema version 48): the matches as they were and as it left them, and which
of the profile's series it moved. It is applied as the records are put together and never written into them, so its
Undo (deleting the row) is exact; it goes with its profile.

```mermaid
erDiagram
    users |o--o{ labmaps : "created or changed"
    imports |o--o{ labmaps : "made by its review"
    profiles ||--o{ labmap_changes : "re-files its results by"
    users |o--o{ labmap_changes : "made"

    labmap_changes {
        int id PK
        int profile_id FK
        int series "how many series it charts under another test; 0: none, kept for its Undo only, a while"
        text value "🔒 JSON: series id to the name it is charted under, the matches before, the matches after"
        int created_by FK
        int at
    }
    labmaps {
        int id PK
        text lookup "HMAC of importer, name, unit, LOINC (unique)"
        text importer "manual: hand entry"
        text source "🔒 JSON: name, unit, LOINC as reported"
        text target "🔒 series name; NULL: keep as its own"
        int created_by FK
        text created_name "the username then"
        int created
        int changed_by FK
        text changed_name
        int changed
        int import_id FK "its import, until undone"
        int used "another import saved with it"
        int profile_id FK "whose own; NULL: every profile's (an admin's)"
    }
```

## Settings (per profile, per user or per install)

What used to be a `settings.json` per profile (key labs, lab nicknames, workout rules...) is one row per setting in
**settings** (`server/settings.py`, #35). The registry there says, for each setting, whether its value belongs to a
profile (`profile_id` set), to an account (`user_id` set, the same on every profile) or to the whole install
(neither), and who changes it: a profile's owners and editors, the person themself, or admins. The page reads the
merged value: the default, then the install's row, then the profile's, then the user's. A value that can hold health
information (lab names, rules) is encrypted in `sealed`; any other is plain JSON in `value`. `profiles.settings_seeded`
marks a profile whose settings were seeded (from its own `settings.json` at the upgrade, or the setup build's the first
time the build is loaded into it), so a later rebuild never fills one in again.

```mermaid
erDiagram
    profiles |o--o{ settings : "has"
    users |o--o{ settings : "has its own, and changed"

    settings {
        int id PK
        text key "the registry's key, e.g. overview.keyLabs"
        int profile_id FK "set: a profile's"
        int user_id FK "set: an account's; neither: the install's"
        text value "JSON, for a setting with no health information"
        text sealed "🔒 JSON, for one that can hold some"
        int changed
        int changed_by FK "NULL: a migration, import or the setup build"
    }
```

One row per key and owner (a unique index on `key`, `IFNULL(profile_id, 0)`, `IFNULL(user_id, 0)`).

A stored name map is the whole map: the default's names are in it only while it holds them. Since #1332 a lab
`labNicknames` doesn't list shows by Sanguity's name for it (`lab-aliases.json`'s `display`), so (#1333) an entry
equal to its own name, `{"Platelet Count": "Platelet Count"}`, is how a lab keeps the name in its records: renaming a
lab to it keeps it, where Sanguity has another name for the lab, and renaming one to nothing (the page's **Use
Sanguity's name**, or Sanguity's name typed where it's shown) takes the entry away; Sanguity's name sent as a name is
kept as one, since only the page knows whether another lab hides it (`settings.rename`; a result source's tag is as
before). A map from before, which showed a lab it
didn't list by the records' name, was filled once at start-up (`labNicknames.kept`, above), and an export's
`settings.json` from before (`"_format": "sanguity-settings/2"`) is filled as it's loaded; an export made now says
`sanguity-settings/3`.

An install row can be a server setting the environment can set too (#999): its registry entry names the variable
(`env`, one of `server/config.py`'s `VARS`), and the row is plain. The server reads it through `config.setting(NAME)`
wherever it's used: the environment's value when the variable is set (not empty), else this row, else the default.
Such a row is read over a read-only connection of its own, at most every two seconds, and at once after a change.

The `units` setting (#41) is a user's row, plain JSON (`{"lab", "weight", "temperature", "height"}`). The conversions it picks
from aren't stored: each lab series the page loads carries its exact ones (`conv`, from `server/units.py`) when the
records are put together, and the page converts as it draws, keeping what was reported.

Household (#1669, `server/household.py`) keeps nothing of its own: it reads each profile's records as the profile's own
pages do, and no table or schema step was added. Its two choices are the person's own settings (user rows, plain JSON,
changed under Settings → You → Display or in Household's **Choose profiles**; an admin can't set them for someone else):
`household.left` (the profiles left off Household: a list of profile numbers, whole numbers, each once, at most 500; default
none chosen, which leaves off only the demo profile; once saved, the list is exactly the profiles left off;
numbers of profiles the account isn't on are ignored when read and dropped
when it is next saved) and `household.start` (on or off, default off: open Household, not the last profile,
when signing in or opening Sanguity, while the account looks after two or more profiles; the demo profile doesn't count).

Saved views of the Documents tab (documents 5, #1402, `server/docviews.py`) are each account's own, on each profile, and
add no table or schema step. The user setting `documents.views` (a user row, sealed) holds `{profile uid: [{name,
filters, q, sort, pin}]}`: at most 20 views a profile, at most 3 pinned, 32,000 characters in all. It's keyed by the
profile's `uid` (version 59), never its number. `GET …/settings` gives a page this profile's list alone
(`settings.of_profile`); `GET /api/settings/user` and the Settings screen leave it out, and only `PUT
/api/profiles/{pid}/doc-views` writes it (the settings routes answer 404). Entries of profiles the account is no longer
on are unread, and are dropped when its access ends or the profile is deleted (`docviews.drop_without_access`, from
`accounts.end_lost_access` and `profiles.delete_profile`), and when it next saves its views. A backup restores the backup's, as it does every account's
settings; Export everything carries none.

Reference ranges from settings (#44, `server/ranges.py`) are an ordinary profile setting, sealed: `ranges.overrides`
(a list of `{lab, unit, sex: "any"|"female"|"male", ageFrom, ageTo, low, high}`, ages in whole years and inclusive,
either end open), applied when the page or the visit summary reads the records, never written into them. The birth
date and sex they are matched against are About this person's.

About this person (#194, `server/person.py`) is six profile settings, sealed, not among the Settings screen's sections
(the profile's page → About this person changes them, `www/js/about.js`; Settings' from #267 to #1166): `person.birthDate` ("" or
YYYY-MM-DD), `person.sex` ("", "female" or "male": the sex labs base reference ranges on) and `person.heights` (a list of `{date, cm, unit}`, oldest first, one per day: the
height in centimetres to two decimals, and `unit` "cm" or "ftin", how it was typed); and, since #197, `person.maxHr`
(a measured maximum heart rate in whole bpm, 0 when not set, for heart rate zones); and, since #196, `person.dueDate`
("" or YYYY-MM-DD: for a baby born early, the day they were due, after the birth date and at most 20 weeks after it;
growth charts use it for the corrected age before 2 years; no schema step, a setting like the others); and, since #234,
`person.targets` (targets of the person's own for home readings, as their care team gave them, `server/targets.py`:
`{measure: target}` for "bp" (`sysLow`, `sysHigh`, `diaLow`, `diaHigh` in mmHg), "glucose" and "cgm" (`low`, `high` in
mg/dL), "temp" (°C), "spo2" (%), "weight" (kg) and, since #298, "steps" (steps a day), each bound optional but not both, with `unit` as typed, `by` (who set
it) and `on` ("" or YYYY-MM-DD); no schema step). For time in that CGM range, the watch summary's `glucose_dist` metric
counts each CGM day's readings by whole mg/dL (`[lowest, count at it, at the next, ...]`, `server/glucose.py`), sealed
with the rest of the summary; `GET …/watch` turns it into the day's shares (`glucose_own_lt/in/gt`) and never sends it. **Schema version 30** moved #44's
`ranges.birthDate` and `ranges.sex` to `person.birthDate` and `person.sex` for every profile, once, by renaming the rows
(the sealed values are unchanged); a `settings.json` from before (an export, the setup build's) is read with the old
names as the new ones.

Edits (#33) gained two actions in **schema version 34** (#237), which made the table again with a wider `CHECK` and
copied every row: `kind` moves an entry to another category, and `kind_rule` keeps doing it for a source's new
imports; a rule's `target` is the HMAC of `"rule:"` and a hash of the source, kind and title, not of an event's key.
Edits made at once to similar entries share a `batch` id in their sealed `value`, and are undone together. Since #937 an
edit of a lab event or a lab day also keeps, in its `value`, what it held (`holds`, and a merge's `other_holds`: its
rows' records, else their tests), as every import's lab event of a day shares the day's key; it finds only the one
holding them. An edit from before keeps finding every event with its key. A lab event's or a lab day's new date
also keeps the time zone it was typed in (`tz`), and a lab day's hide that it hides only the lab events on it then (`only`).

Until schema version 31 one key outside the registry lived here too: `summary.questions`, a profile's draft of
questions for the visit summary (#48), shared by everyone the profile was shared with. Each person kept their own in
`summary_drafts` (schema 31-67); schema version 68 moved each into their own [visit prep](#visit-prep).

## Visit summary drafts (until schema version 68)

From schema version 31 to 67 the questions a person typed for the visit summary (#48) were kept as their own draft, one
per account and profile (#219), in `summary_drafts` (`sealed`: the text, encrypted), gone with the account, the profile
or the account's access to it (the trigger `summary_drafts_unshared`). **Schema version 31** made the table from each
profile's one shared draft; **schema version 68** (PREP-2) moved each draft into its writer's own
[visit prep](#visit-prep) and dropped the table, its index and its trigger.

## Visit prep

A profile's visit prep (`server/visitprep.py`, #1668; schema version 67, PREP-1): **visit_preps** holds one row per
appointment someone prepares for, its `body` encrypted: the appointment as it was ({ident, t, title, who, where}, so it
still reads once the appointment leaves the records), the visit it's matched to after, and whether it's done.
**visit_prep_items** are the questions, notes and references (a journal entry, a lab result, a follow-up, read from the
records when shown, never copied) in order, under a prep or, with `prep_id` NULL, under the profile's general prep, which
has no row; `body` encrypted. `private_to` is the only account an item is for, NULL when it's shared with everyone who
can see the profile: no one else sees a private item, an owner neither. A private item goes with its account (CASCADE)
or that account's access to the profile (the trigger `visit_prep_items_unshared`); a shared one stays, its writer's name
kept. Written through `…/prep` (`server/routes_prep.py`, visit-prep 3): a viewer makes an appointment's prep and items
only they see; owners and editors write shared items. Removing a prep removes its shared items and the remover's own;
anyone else's private items in it move to the general prep. The activity log's entries about a private item have
`item` "private" (`activity.PRIVATE`), read by its writer alone. Export everything (visit-prep 8) holds every prep (its
appointment, the visit matched as `{t, title}`, done or not) with its shared items in data.json's `prep`, and the exporting
account's own private items apart, in `prep/only-me.json`, never anyone else's. Loaded again, a prep is found by its
appointment's identity (one there is left as it is, only its missing items added), else made by nobody here, its writer's
name kept; an item the loader sees already, made by the same person at the same moment, isn't added twice; references
to the journal and follow-ups are found through what the same load put back, else dropped (a result's kept as it is).
Shared items come back shared. The own ones come back only on the import page, private to the account that uploaded
the export while it's a member of the profile, and the file then leaves the upload; never in anyone's Export everything
before that, and the command line, with no account, leaves them out. Own items whose appointment has no prep go to the
general prep. Nothing an export Sanguity wrote is refused for the limits: a prep the profile has no room for
(`PREPS_MAX`) puts its items in the general prep, and a prep may end above `ITEMS_MAX`, as the app itself can leave one
(adding is refused there until it's under it again). Past `ALL_ITEMS_MOST` items (24,120: twice every prep full), counted
as the account they're written for sees them (the shared ones, and for their own also theirs: never another's Only me
items), the rest of an export's are left out and counted, the shared ones before the own. The visit
summary prints the chosen appointment's prep, or the general one, as the person making it sees it (visit-prep 5).
**Schema version 68 (PREP-2)** moved each questions draft in: one item, private to its writer, position -1, its body the
draft's sealed text, read as its lines and written as items on its writer's first change. A draft whose account or
profile was gone (only where foreign keys were once off) was left out: nobody's to read.

```mermaid
erDiagram
    profiles ||--o{ visit_preps : "has"
    profiles ||--o{ visit_prep_items : "has"
    visit_preps |o--o{ visit_prep_items : "holds"
    users |o--o{ visit_prep_items : "keeps private"

    visit_preps {
        int id PK
        int profile_id FK
        text body "🔒 JSON: the appointment as it was, the visit matched, done"
        int created_by FK
        text created_name
        int created
        int changed_by FK
        text changed_name
        int changed
    }
    visit_prep_items {
        int id PK
        int prep_id FK "NULL: the general prep"
        int profile_id FK
        int private_to FK "NULL: shared"
        int position
        text body "🔒 JSON: kind, text, reference, asked or not, answer"
        int created_by FK
        text created_name
        int created
        int changed_by FK
        text changed_name
        int changed
    }
```

## Connected sources

A profile can be connected to a provider's or insurer's FHIR API by signing in to it (#32), and is then kept up to
date on a schedule (#91; `server/connections.py`, `server/smart.py`, `server/sync.py`). How sign-in works is decided
in [connected-sources-oauth.md](connected-sources-oauth.md): each install registers its own app with each vendor.

- **smart_clients** is what an admin set up per source (install-wide): the FHIR base (issuer), the client ID, the
  client secret where the vendor issued one, how the app authenticates and the scopes to ask for, and the discovery
  its last test read. The server contacts no host for that source other than the issuer's and those its discovery
  names for the token, revocation and registration endpoints. Its FHIR base can't change while a profile is
  connected to it (#926): a connection's tokens belong to the server at the address it was made with.
- **connections**: one per profile and source. The access token, the refresh token or (with Epic's dynamic
  registration) the private key and dynamic client ID are one encrypted JSON value, deleted on disconnect, as is the
  patient id. `cursor` is the `_lastUpdated` to ask after, per resource type; `state` is `active`, `needs reconnect`
  (the vendor ended access) or `disconnected` (kept, without credentials, so the count and the history can name it).
- **connect_pending**: a sign-in between leaving for the vendor and coming back, at most 10 minutes. Only a hash of
  `state` is stored; the PKCE verifier is encrypted; it is bound to the session that started it and used up on
  return, whatever the outcome.
- **imports.connection_id**: the connection an import came from (the first pull, then each sync, origin `sync`).
- **sync_changes**: what a sync changed in place (an event, or an entry of an import's profile-wide lists), with what
  it was before, so undoing that sync puts it back. A later sync that changed the same record again inherits the
  "before". Since #869 an upload's import has them too, and an event's "before" may list results (`"results": [[result
  id, its body before]]`): results here that their source sent again, amended (a re-pull or a re-sent FHIR
  Observation's corrected range), updated in place with their drawer rows (server/preview.py update()), never copied;
  undone with the import. Since #920 so are an upload's records of any other kind that their source sends again
  saying something else (preview.change(): a medication stopped, a problem resolved, a claim processed). A listing or
  fill sent again under another name takes its medication's reminders, doses and side effects along (#960,
  medications.follow), and its "before" says what moved (`"moved"`, as a rename's edit keeps it, #954), put back with
  the import's undo. Where the start-up merge (`records.merge_copies`, #1068) joined several copies that one import held,
  its "before" also keeps the words of that import's other copies (`"copies"`); Undo puts back only what was there before
  the import and doesn't read them. The merge leaves the changes of the one record as if it had been one all along: one
  for each import that brought a later copy or changed any of them; where a sync wrote a lab row on a copy no longer
  shown, or a later copy brought one again, in the words the shown one already had, that "before" names the row
  (`"wrote"`), and undoing an earlier import leaves what came after it as it says. Where an import's list holds two entries of one key
  (two servers'), a pull writes its own server's, and its "before" says which (`"server"`: the one the entry names
  since, `""` for the connection's own or none). The merge leaves copies apart wherever a word one of them ever said (a
  lab copy's: its row and its result) would be in neither the record kept nor its changes. A connection's own record
  that a sync has since named another server's is joined with one never so named only where that one was last written
  before the other was brought in, and no copy of another kind is there. The kept lab event says of its report (its line
  and its details beside the rows), and names the server, what the latest copy says, its changes keeping the earlier
  ones'; no lab event is made to hold rows of two servers, by the same rule. `"wrote"` names the report's words the same
  way (`["line"]`, `["details"]`). A row a sync left
  behind its result (while copies were unmerged, it wrote every result and one copy's row) is paired by what the result
  said before.
- **smart_clients.waiting** (schema version 29, #165): when an admin marked the source as waiting for the vendor's
  review, NULL otherwise. While it is set nobody can connect the source, its client ID may still be empty, and
  Portals and health plans tells people to upload the portal's export meanwhile.

Beside the rows, each connection keeps every FHIR resource it has read, the newest version of each, sealed in
`profiles/<id>/connections/<connection id>` (a lab day is rebuilt from all of them); it is deleted on disconnect.
Each pull's raw answer is kept as an upload, like an import's files.

Schema version 21 adds what a connection pulls and how it warns (#99, #101, #102):

- **connections.kinds** and **since**: the person's choice of records (`connections.KINDS`: labs, vitals, visits,
  problems, medications, documents, claims) and the date to pull from; NULL is everything the access allows, from
  the beginning. **connect_pending** keeps the same two from the start of a sign-in to its return. The cursor's
  keys name each search with its parameters (`Observation?category=laboratory&date=ge2021-01-01`), so a kind turned
  on later is pulled from the beginning; a connection from before version 21 keeps its plain type names.
- **connections.attach**: the connection's own attachment rules (`{auto, max_mb, types, budget_mb}`), over the
  install's settings `sync.*` in **settings**; **attach_bytes**, what it has fetched, for its total.
- **connections.warned**: when the "stopped syncing" warning went into the profile's activity log, so it goes in
  once; cleared when a pull works or the connection is signed in again.
- **sync_skipped**: attachments a pull left out (by its rules), one row per attachment address (a SHA-256 of it);
  the address, its record's source key, title, kind, size and why are encrypted. `import_id` is set once it is
  fetched anyway, by that import, and goes back to NULL (listed again) when that import is undone.
- **sync_removed**: the rows "remove the records of a kind" took out (events, a series with its results, or the
  entries of an import's profile-wide list), encrypted, under the import that removed them. Undoing that import from
  the history puts them back in their own imports, with their ids where those are free (a result's too). An event's
  row keeps its `sync_changes` (what pulls kept of it for Undo, which go with it) and, for a lab event, the lab days it
  was taken out of as they were (#914), so it goes back in them, or in one made again.
- **imports.note**: what a sync import that isn't a pull did (removed a kind, or fetched an attachment), encrypted,
  for the history's label and counts; what was typed in, counted; and for an uploaded Sanguity export, which rows of
  corrections and changes to medications it added (their ids and a hash of what each said) and what was kept by a medication's name before one
  gave that name to another (`server/brought.py`), for its Undo. In phone mode an upload's instead: the id and a print of
  each row it wrote outside its records (`phone_undo.py`, whose `NOT_NOTED` names the tables left out and why), whole, each
  row it changed or took out, what a rename it brought moved (`"moved"`), what each schedule line, dose and side effect was set
  on (`"of"`), the lines it stopped or paused (`"stopped"`) and the names its records' medications had before it (`"named"`), for its undo.

```mermaid
erDiagram
    profiles ||--o{ connections : "connected to"
    smart_clients |o--o{ connections : "set up for"
    connections ||--o{ imports : "brought"
    imports ||--o{ sync_changes : "changed in place"
    connections ||--o{ sync_skipped : "left out"
    imports |o--o{ sync_skipped : "fetched by"
    imports ||--o{ sync_removed : "removed"
    events |o--o{ sync_changes : "was"
    sessions ||--o{ connect_pending : "started"
    jobs |o--o| connections : "first pull"

    smart_clients {
        int id PK
        text name
        text vendor "epic, oracle, other"
        text issuer "FHIR base (unique)"
        text client_id
        text secret "🔒 NULL: public client"
        text auth "public, confidential, dynamic"
        text scopes
        text discovery "JSON, public"
        int tested
    }
    connections {
        int id PK
        int profile_id FK
        int client_id FK
        text source "name when connected"
        text issuer
        text patient "🔒"
        text credential "refresh, jwt, access"
        text secret "🔒 JSON: tokens or key"
        text scopes "granted"
        int expires
        text state "active, needs reconnect, disconnected"
        text cursor "JSON per type"
        int first_job FK
        int last_sync
        int next_sync
        int failures
        text error_kind "unavailable, access, other"
        text last_error "🔒"
        text report "🔒 JSON per type"
        text kinds "JSON, NULL: all allowed"
        text since "YYYY-MM-DD"
        text attach "JSON rules, NULL: the install's"
        int attach_bytes
        int warned
    }
    sync_skipped {
        int id PK
        int connection_id FK
        text ref_hash "SHA-256 of the address"
        text detail "🔒 JSON"
        int found
        int import_id FK "fetched anyway"
    }
    sync_removed {
        int id PK
        int import_id FK "the removal"
        int home_import FK
        text what "event, series, meta"
        text row "🔒 JSON"
    }
    connect_pending {
        text state_hash PK "SHA-256"
        int session_id FK
        int profile_id FK
        int client_id FK
        int connection_id FK "a reconnect"
        text verifier "🔒"
        text token_url
        int expires
    }
    sync_changes {
        int id PK
        int import_id FK
        int event_id FK
        int meta_import FK
        text previous "🔒 JSON"
    }
```

## Outside contacts

Every request Sanguity's server makes to another host goes through `server/net.py` under a permit from
`server/outside.py` (#97, #59): a connected source's hosts (as its admin-tested discovery names them), or the host of
a SMART Health Link someone confirmed. Each contact is recorded before anything is sent: in the activity log, and in
**outside_contacts** (schema 20), one row per profile, purpose and host with the first and last contact and a count,
for the outside-connections view in Settings → Install. Only the host is kept, encrypted (a Health Link's host can say
where someone is treated); never a path, query, token or key. `profile_id` is `NULL` for a contact with no profile
involved (an admin's "Test this connection"); a profile's rows go with it.

```mermaid
erDiagram
    profiles |o--o{ outside_contacts : "contacted for"

    outside_contacts {
        int id PK
        int profile_id FK "NULL: no profile"
        text purpose "Connected source: sync, SMART Health Link, ..."
        text host "🔒 host[:port]"
        int first
        int last
        int count
    }
```

## Calendar feeds

A **calendar feed** (`server/calendar.py`, #51) is the private address a person's own calendar app fetches to show the
profile's upcoming appointments and expected lab draws. There is one per person and profile. The address carries a
random token, and only its SHA-256 is kept in `token_hash`, as for sessions. A feed works only while its person can
still view the profile: the membership and the account are checked at every fetch, and the row is deleted once they
can't, and on Sign out all other devices, an admin's reset and a recovery-code sign-in (#590). Fetches aren't logged, only the
time of the last one; making, rotating and revoking a feed are logged in the profile's activity (`calendar`).

```mermaid
erDiagram
    profiles ||--o{ calendar_feeds : "is shown in"
    users ||--o{ calendar_feeds : "subscribes with"

    calendar_feeds {
        int id PK
        int profile_id FK
        int user_id FK
        text token_hash "SHA-256 of the address's token, unique"
        text details "minimal (default) or full"
        int labs "also expected lab draws"
        int meds "also medication reminders (#162)"
        text tz "the zone of the browser that set it up"
        int created
        int rotated "when the token was last replaced"
        int last_fetched
        int internet "1: may be fetched through the sharing port (#1339)"
    }
```

One row per profile and user (unique). `internet` (schema version 73, SHR, #1339) is 1 for a feed that may be fetched
through the sharing port (Settings → Install → General → Sharing port); every feed made before that step is 0, so
turning the port on shares none of them. A plain number, not encrypted.

## Share links

A **share link** (`server/share_links.py`, #47) lets someone without an account read part of a profile: the
sections, labs and date range an owner chose, read-only, until it expires (at most 90 days) or an owner revokes it.
As for sessions and calendar feeds, only the SHA-256 of the link's token is kept, in `token_hash`. A link works only
while the owner who made it is still an owner with an account that isn't disabled; if that account is removed,
`created_by` becomes `NULL` and the link stops. Once its maker isn't an owner, the link is revoked for good (#590):
`revoked` is set with `revoked_name` left `NULL` (no one revoked it), listed as stopped with its maker. Every view is counted here and logged in the profile's activity
(`link`, actor "share link", with the viewer's address). Revoked and expired links stay listed for 30 days, then
are deleted. `internet` (schema version 73, SHR, #1339) is 1 for a link that may be opened through the sharing port;
every link made before that step is 0. A plain number, not encrypted; a restore keeps today's, with the rest of the row.

```mermaid
erDiagram
    profiles ||--o{ share_links : "is shown through"
    users ||--o{ share_links : "made"

    share_links {
        int id PK
        int profile_id FK
        int created_by FK "NULL: the account is gone, so the link is too"
        text created_name "the username then"
        text token_hash "SHA-256 of the link's token, unique"
        text label "🔒 what the owners call it"
        text scope "🔒 JSON: sections, labs, from, to"
        int created
        int expires
        int revoked "NULL while it works"
        text revoked_name
        int views
        int last_viewed
        int internet "1: may be opened through the sharing port (#1339)"
    }
```

## Backups (install-wide)

The backups themselves are files in `BACKUP_DIR` (`server/backup.py`); `backup_runs` (schema version 28, #200) is
what Settings → **Backups** asked for and how it went: **Back up now**, the schedule's backups (origin
`schedule`, made by "scheduled backup"), the backup a one-click update makes before it updates (origin `update`, made
by "updater", #1598: see [Updates](#updates-install-wide)) and **Check a backup**, one row each. `server/backup_jobs.py` runs them in
turn in the background (`queued` → `running` → `done` or `failed`), and the page polls the one running. A check
that ran and found the backup damaged is `done` with `ok` 0 and what it found in `message`. A backup's file is named
before the database is copied, so a database restored from that backup knows its own row; at start-up, rows left
running are marked done if their file was finished, failed otherwise. The newest 100 rows are kept. Nothing here is
health information (file names, sizes, row counts), so nothing is encrypted. The schedule and how many backups to
keep are in `meta` (`backup.schedule`, `backup.keep`). A backup also holds the watch receiver's data (#227, see
[the watch receiver's own database](#the-watch-receivers-own-database)); a check's `result` then has its counts too,
cycle records compared but not named (only a profile's owners and editors may know they're kept).

**What a restore keeps (#917).** A restore brings back records only: the backup's database is brought up to date in
the folder below, and given today's `users` (by id and name, so records keep who made them; every column of the
row today's, the wrong authenticator codes since the last right one, `totp_fails`, #928, among them), `devices`,
`recovery_codes`, `passkeys`, `signin_failures`, `memberships`, `share_links`, `calendar_feeds`, each profile's phone
upload secret (the `_watch.receiver` settings row) and its cycle tracking (the `_cycle` row, #964: none where today's
has none), and the `require_2fa`, `setup_code` and `watch_legacy_retired` meta
rows from the database it replaces, every `sqlite_sequence` count moved past today's (#588); `sessions` is emptied.
Off-site copies' tables and `offsite.*` meta rows are today's too ([below](#off-site-copies-install-wide)).
A profile whose cycle records the backup holds and today's tracking doesn't keep (off now, or a deletion asked for
since) is noted in the `cycle_restored` meta row, sealed, and its records deleted as turning tracking off deletes them
once the files are back (`cycle_tracking.restored`, again at the next start if a stop came between), the note with
them.
`smart_clients` is today's (by id and issuer, client secrets included), and so is each connection but its place in
what it pulled (`cursor`, `pending_cursor`, `first_job`, `last_sync`, `report`, `attach_bytes`, the backup's, so it
pulls again what came since); one today's database hasn't, or has disconnected, is disconnected, its tokens and store
gone; one connected since is added with nothing pulled. A phone upload secret taken away since, with its maker's
access (#929), stays away: there's no `_watch.receiver` row of today's to bring, and the receiver's secrets file is
written from the database when the app starts. The lab-name matches reviews made (`labmaps`, a profile's own since
#927) are records, not access: each is what an import of that profile chose and goes with that import's Undo, so
they're the backup's, each still its own profile's. A
profile the backup has that today's database hasn't comes back with no memberships, and the restore names it.
Today's access is kept by profile, not by number (#1189, schema version 59): a profile's `uid` (random for one made
since, `p<id>.<created>` for one made before, so every copy of an install agrees on it) must be the backup's as well
as its id, so today's profile N that is another profile (made on another copy of the install, or a number given again
before version 39) gives none of its memberships, links, feeds, notifications, phone secret, cycle tracking or
connections to the backup's profile N, which comes back with nobody's access; the restore names both. Each person's
private visit prep items are records, the backup's: they're set aside while today's `memberships` replace the
backup's (which fires `visit_prep_items_unshared`) and put back where the membership still is, matched by `private_to`
(`backup.WITH_ACCESS_TRIGGERS`, #1189). An older backup is upgraded first, so its visit-summary questions drafts are
among them (schema version 68 moved them in). With no
database to replace, one that can't be read (`quick_check` fails or it isn't a database: damaged, #958) or one whose
pepper isn't the backup's (another install's), all of it is the backup's, everyone signed out all the same, and the
restore says so (`backup._ready`). The receiver's data is staged only after that, once the restore will go ahead.

**What a restore replaced (#595).** A restore (`server.manage restore`, with the app stopped) moves the database,
`profiles/` and `build/` it replaces to `DATA_DIR/before-restore-<time>/` (`-1` added for a second restore in the same
second). That folder may hold a profile deleted before the restore, or since, so it is deleted `RESTORE_KEEP_DAYS`
(30) after the restore (the later of its name's time and its last change): at start-up and hourly while the app runs
(`backup_jobs.sweep_replaced`), or at once by an admin's **Delete now** on Settings → Backups, which lists them. A folder
is renamed `.deleting-…` before it's deleted, so a stop halfway leaves nothing that looks newer; what's left goes at
the next sweep. Only names a restore gives are touched, never a link. Each deletion is an account event
(`backup.replaced`, by "time limit" or the admin). A backup never includes it: it takes only the database, `profiles/`
and `build/`. So is the phone and watch data a restore leaves in `DATA_DIR/watch-restored-<time>/` when it can't write
the receiver's `keys/` folder, for the operator to move in by hand (#603): listed beside them, deleted as long after.

```mermaid
erDiagram
    users ||--o{ backup_runs : "asked for"

    backup_runs {
        int id PK
        text kind "backup or check"
        text origin "manual, schedule or update"
        text state "queued, running, done or failed"
        text file "the backup's name in BACKUP_DIR"
        int size "bytes, once made"
        text stage "with done and total: how far it has got"
        int ok "a check: 1 good, 0 not"
        text message "why it failed, or what a check found"
        text result "JSON: a check's counts, or the backups a backup removed"
        int created_by FK "NULL: the schedule, or the account is gone"
        text created_name "the username then, scheduled backup or updater"
        int created
        int started
        int finished
    }
```

## Off-site copies (install-wide)

Off-site copies (#156, `server/offsite.py`; schema version 69, OFF) are each backup sealed again and sent to storage
the admin chooses. **offsite_copies** has one row per copy at a target. `target` is the SHA-256 hex of the kind, the
address, the bucket (none for WebDAV) and the folder within it, so a change of target starts a fresh list. `name` is the local
backup's. `size` and `sha256` are the sealed copy's. `key_id` is the outer key's id, hex: which data key the copy needs
(an id, not a secret). `state` is `present`, `deleted`, `missing` (gone from the storage's listing) or `expired` (aged
out by the storage's own rule), and `gone` is when it was deleted or found missing. `check_ok` is 0 for a copy that
failed its check, and for one a WebDAV folder lists with another size than was sent. **offsite_runs** is as
`backup_runs`, with the kinds `upload`, `check`, `fetch`, `prune`, `rekey` and `list`. While a run hasn't ended well its
`result` can name this install's key envelopes that never hold off deletes: `retired` (names) and, on WebDAV, `sent` (each
name with the first 20 bytes sent there, hex: the envelope's magic, key id and nonce). Neither holds health
information, so nothing in them is encrypted.

The settings are the install's, section `offsite`, changed only under Settings → Install → Backups → Off-site copies
(`settings.OWN_PAGES`: the other settings routes and `server.manage config` refuse them). None holds a sign-in. `meta`
holds `offsite.secret` (the storage's sign-in), `offsite.recovery` (the recovery phrase), `offsite.keys` (older data
keys a copy still needs) and `offsite.hostkey` (an SFTP server's pinned key), sealed with the data key and sealed again
after a key rotation (`atrest.seal_everything`), and `offsite.uid` (this install's random id, the key envelope's
writer) and `offsite.lockMost` and `offsite.envelopes`, plain. `offsite.envelopes` is JSON `{"asked", "tried", "left", "known"}` (`known`: while a phrase is kept, this install's own envelopes at each target, as last listed; they become `left` when it is forgotten): when the recovery phrase was turned off while it is still kept (and when its envelopes were last tried to be deleted), and, by target, the key envelopes this install wrote that are known to be still at the storage (their names and when the storage last changed them), so they stay named, and are tried again, after the runs that named them are gone. `offsite.lockMost` is JSON `{"days", "until"}`: the longest lock a copy (or a key
envelope) was sent under while its locks last, and when the last of them ends (`offsite.note_lock`), so lowering "Lock
each copy for" never lets a copy the storage still locks be chosen for deleting; one that can't be read keeps every copy
from the last 365 days.

`offsite.secret` is `crypto.enc` of JSON `{"access_key_id", "secret"}` for S3 or `{"password"}` for a WebDAV folder, whose
user name is the setting `offsite.user` (`server/offsite.py:572-587`). Its shape says which kind it's for, also while
off-site copies are off (`offsite_jobs._secret_kind`).
`offsite.recovery` is `crypto.enc` of the phrase's 16 bytes in base64 (`server/offsite.py:606-614`). `offsite.uid` is
32 hex characters, made the first time the off-site thread needs one (`server/offsite.py:617-626`). A run works in a
folder named `.sanguity-offsite-*` in the backups folder (mode 700, `server/offsite_jobs.py:625-627`), removed when it
ends and at start-up (`backup.clean_leftovers`, `server/backup.py:643-668`). `offsite_runs.message` is one of the
thread's own sentences, never what the storage said (`server/offsite_jobs.py:585-589`).

A restore keeps all of it as today's (`backup.INSTALL_META`, `backup.OFFSITE_TABLES`), so an older backup never takes
the server back to an older recovery phrase than the one the key envelope is under, or forgets an older key a copy
still needs. Disaster recovery takes the backup's, except `offsite.uid` and `offsite.recovery`: the recovered install
is another writer to the key envelope, and the restore asks for a new phrase.

```mermaid
erDiagram
    users ||--o{ offsite_runs : "asked for"

    offsite_copies {
        int id PK
        text target "SHA-256 hex of the kind, address, bucket or folder and folder within it"
        text name "the local backup's name"
        int size "bytes of the sealed copy"
        text sha256 "of the sealed copy"
        text key_id "the outer key's id, hex: which data key it needs"
        int uploaded
        int checked "when it was last checked"
        int check_ok "1 the check passed, 0 not"
        text state "present, deleted, missing or expired"
        int gone "when it was deleted or found missing"
    }
    offsite_runs {
        int id PK
        text kind "upload, check, fetch, prune, rekey or list"
        text origin "manual or schedule"
        text state "queued, running, done or failed"
        text file "the backup's name"
        text stage "with done and total: how far it has got"
        int done
        int total
        int ok "a check: 1 good, 0 not"
        text message "why it failed"
        text result "JSON"
        int created_by FK "NULL: the schedule, or the account is gone"
        text created_name "the username then, or scheduled backup"
        int created
        int started
        int finished
    }
```

## Updates (install-wide)

`update_runs` (step UPD, #1598) is the install's one-click updates: one row each time an admin chose **Update now**,
with the versions from and to (`from_version`, `to_version`), its `run` (the id the updater's mailbox files name, a
new UUID each time), how far it has got (`state`, with the updater's `stage` words), the backup made before it
(`backup`, its file name, written before that backup's copy is made, so the backup's own database names it for
`restore --rollback`), why it ended as it did (`message`), who asked (`created_by`, NULL once the account is gone, and
`created_name`, the username then) and when it was asked for and ended (`created`, `finished`). Its states are
`requested` → `preparing` → `backing_up` → `applying` (or `rolling_back`), then one of `done`, `rolled_back`,
`failed`, `cancelled` or `stuck`; at most one is open (any of the first five) at a time. The newest 50 that have ended
are kept. Nothing here is health information (versions, states, a backup's name, the updater's cleaned words), so
it's plain, on purpose. While a run holds the freeze (from the backup until it ends, every write waiting), the `meta`
row `update.freeze` names it and when it started, so a restart keeps the freeze; one whose run has ended is taken away
at start. The `meta` row `update.dismissed` holds the run whose went-back or stuck notice an admin dismissed (Settings, every page's notice), kept by a restore as the freeze is. A restore that keeps today's access keeps today's update history whole too, and today's freeze or none
(`backup._keep_access`): the backup's rows would say a run is under way that ended since. Disaster recovery and
`restore --rollback` keep the backup's. A run the updater's runner took and never finished keeps the freeze until
`python -m server.manage update --end` ends it as failed (`server/manage.py:763`), which takes the `meta` row away too.

```mermaid
erDiagram
    users ||--o{ update_runs : "asked for"

    update_runs {
        int id PK
        text run UK "the run's id in the updater's mailbox (a UUID)"
        text from_version
        text to_version
        text state "requested, preparing, backing_up, applying, rolling_back, done, rolled_back, failed, cancelled or stuck"
        text stage "the updater's words for how far it has got"
        text backup "the backup made before it, its name in BACKUP_DIR"
        text message "why it ended as it did"
        int created_by FK "NULL once the account is gone"
        text created_name "the username then"
        int created
        int finished
    }
```

## The watch receiver's own database

The phone receiver (`watch/receiver.py`) keeps a database of its own per profile, `WATCH_DIR/watch.db` (or
`WATCH_DIR/profiles/<id>/watch.db`), apart from `sanguity.db`: held in memory and saved whole, sealed with the data key,
after uploads; `raw/` beside it keeps every upload, sealed too, and `--reprocess` builds the database again from it.
It has no numbered steps: each table is made if missing (`CREATE TABLE IF NOT EXISTS`) when the receiver starts, and
what a new table needs from earlier uploads is read from `raw/` once (marked in its `meta` table); a table whose
shape changed is brought up to date then, its rows kept (#1944: `totals`, a day's steps, distance and calories, one row
a day before, is one row a day per sender, `health_connect` for the Android app's, and the rows from before are the
Android app's, but for those an iPhone's upload still in `raw/` sent, by day, sequence and figures: they are made the
iPhone's, once, at the next start, #2043). The app reads the
daily summary it writes (`daily.json`), and, for backups (#227), the receiver's folder read-only (`config.WATCH_STORE`).
An upload is folded in whole or not at all (#1577). A `watch.db` that can't be read (SQLite can't open it, or its seal
fails its check with a key the key file has, an older one included) is moved aside in its folder as
`watch.db.unreadable-<time>` (sealed as it is, when it wasn't), logged, and the slot starts empty, folding in all of its
`raw/` again; the other slots start as they are (#596). The file set aside
isn't backed up, goes with the slot when its profile is deleted, or when a deletion of its cycle records is asked for
(#1728: they can't be taken out of a file that can't be opened; what else it held was folded in again from `raw/`
where `raw/` could be read, so a reading only in an archived upload that can't be read goes with it, and while one
can't be removed the deletion isn't said done and is tried again at each sweep), and keeps no older key from being
removed. A key the key file lacks still stops the receiver: every slot would fail the same way.

**In backups (#227).** Each `watch.db` is copied byte for byte, still sealed: the receiver replaces the file whole
(`os.replace`) when it saves, so the file is always one consistent snapshot and there's nothing to lock. Then every
upload in `raw/`, so those that came after the last save (its `meta` row `saved`) are there too. The manifest has, per
profile, every table's rows (sealed with the data key, #935: the plain manifest names no table), when it was saved
and how many uploads came after; **Check a backup** opens each copy
with the key, runs `integrity_check` and compares the rows. `public/` and `keys/` aren't copied: they're written again
from the database and from the app's. A restore leaves the copy in `keys/restore/` (with `restore.json`); the
receiver, at start, moves `watch.db`, `raw/`, `profiles/` and the files of `public/` (not the folder, which the app
has mounted) to `before-restore-<time>/` and the backup's in, then folds in the uploads after its last save.

**What it keeps, and how long (#593).** A slot's database, uploads, summary, ECG samples and `cycle.json` are kept
while a profile reads the slot or a secret uploads to it. A deleted profile's go when the app says so (`"deleted"` in
the secrets file, #588); an upload whose secret goes while it's being written is taken out again and refused, and one
already queued isn't folded in. A slot nothing names (no secret, and not in the file's `"slots"`, every slot a profile
reads: one a profile deleted before #588 left) is deleted `SLOT_GRACE_DAYS` (7) after the receiver first finds it so,
noted in `orphan-slots.json`; named again meanwhile, the wait starts again; a secrets file from an app without
`"slots"` takes nothing. A `before-restore-<time>/` folder is deleted `RESTORE_KEEP_DAYS` (30) after the restore. These
run at start, before anything is loaded, and hourly.

**Blood glucose (#181)** is `glucose(app, src, id, t, wall, v, kind)`: one row a reading, in mg/dL, from Health
Connect (`hc`, `id` its uuid) or Health Auto Export (`hae`, `id` its time), with its local time and, when the reading
says so, `cgm` or `meter` ([`server/glucose.py`](../server/glucose.py) has the rules). Since #1966 `app` keeps which
Life Dashboard Protocol sender it came from, as `samples.app` does (#1943): `hc` the Android app's, `healthkit_ios` an
iPhone's, another sender's own source (cleaned, never `hc` or `hae`). A database from before has an iPhone's as `hc`;
at its next start the receiver makes those the iPhone's, once, by the uploads in `raw/` that sent them (matched by
source and uuid, or by source and time for one sent without a uuid; no row is added). One whose upload isn't there any
more stays `hc` until the iPhone sends it again with its uuid.

A continuous glucose monitor sends 288 readings a day (one every five minutes); the receiver keeps them all, rather
than only each day's summary, because:

- the same reading arrives again and again (Health Auto Export's "Today" every hour, overlapping syncs), and only the
  readings themselves can be counted once; a day's summary can't be merged with part of the same day sent again;
- Health Connect deletes a reading by its uuid;
- the summary can be made again when how a day is summarised changes, without `--reprocess`.

What that costs, measured for a year of one sensor (`tests/test_glucose.py`): about **10 MB** in `watch.db` with
Health Connect's ids (7 MB from Health Auto Export), and about **3 MB** of gzipped uploads in `raw/`; the summary takes
0.1 s to make. The page gets the days only, about 70 KB a year in `daily.json`, and each day's hours for its
24-hour profile (#303: each hour's count of readings and their 5th to 95th percentiles), about 210 KB a year more,
made again from the readings with every summary (about a third more of its time). Both `watch.db` and `raw/` are in the app's
backups since #227 (above), so a CGM adds about 13 MB a year to each backup; the per-day summaries it hands the
app aren't stored in `sanguity.db`. If years of readings ever outgrow memory, readings older than a few months could
be folded into per-day rows (nothing older is sent again); that isn't needed yet.

**Menstrual cycle records (#183)** are `cycle(app, kind, id, src, day, end_day, v, v2)`: one row a record (flow,
a logged period, an ovulation test, cervical mucus, spotting), kept only for a profile whose owner turned cycle
tracking on (`"cycle"` in the secrets file the app writes); for any other the receiver takes them out of each upload
before it's archived, so they reach neither this table nor `raw/`. Sexual activity is taken out of every upload. The
records go to the app in `cycle.json` beside `daily.json` (sealed, never in `daily.json`), and `sanguity.db` holds
only the setting (a sealed `settings` row, `_cycle`; `purge_upto` in it is the highest upload, import and job id the
latest deletion covers, so an import confirmed before it and saved after brings none, #1068). Turning tracking off, or "Delete all cycle data", asks the
receiver (a new `"cycle_purge"` token) to empty the table, vacuum the database and rewrite every upload in `raw/`
without them; `cycle.json` says which deletion was done. Turned off, the `_cycle` row goes once the receiver has
done that deletion (#935), so nothing in `sanguity.db` outside sealed fields says tracking was ever on: turning it on
or off and deleting are logged in the profile's activity as a setting changed (`settings`), the kind sealed in the
detail (#1546; schema version 62 re-labelled the `cycle` entries an older version logged), and the app's connections
zero the space a deleted or changed row frees (`PRAGMA secure_delete`); the receiver then removes
`cycle.json` and its own note of the deletion, as the app no longer asks for it (#946). Its `app` is `hae` (Health
Auto Export's) or the Life Dashboard Protocol sender's, kept as `glucose.app` is (#1966); `cycle.json` names it Health
Connect, Apple Health (an iPhone's too) or "Another app: <its source>", with `"via": "ldp"` on an iPhone's or another
sender's record. [`server/cycle.py`](../server/cycle.py) has the record types and the rules.
**ECGs and irregular rhythm notifications (#182)** are `ecg(key, start, meta, wave)`: one row each, from Health Auto
Export, by its key (`ecg:` or `rhythm:` and a hash of its start in UTC, [`server/ecg.py`](../server/ecg.py)), so one
sent again replaces itself; `meta` is the event as the summary lists it (classification as the device wrote it,
average heart rate, device...) and `wave` a recording's samples, gzipped JSON in µV (a 30-second recording at 512 Hz
is 15,360 samples, about 50 KB). The summary lists the events without their samples; each recording's are written
beside it as a file of its own, `ecg/<16 hex>.json.gz`, sealed, which the app reads only when that recording's
drawer opens (`GET /api/profiles/{pid}/watch/ecg/{name}`). An ECG from an uploaded Apple Health export is kept the
same way in the profile's folder (`watch/ecg/`, `server/watch_store.py`), one file per recording whichever import
brought it, and removed once no import lists it. Health Auto Export sends a recording as about 1 MB of JSON, kept in
`raw/` like every upload.
**An uploaded Apple Health export's newer measures (#223)** land in the import's own summary in the receiver's shape:
the `bp_*`, `body_temp*` and `glucose_*` metrics, the `bp_readings` and `temp_readings` lists (summed up by the same
code, `apple_health.home_summary`), and `heights` ([day, cm, source, unit], offered on About this person, never a
metric). Laid over the receiver's summary (`watch_store.merge`), a reading in both (the same minute and values) is
listed once. Its cycle records, read only while cycle tracking is on, are never in a summary: they're kept sealed in
`<profile_dir>/watch/cycle/<import id>.json` (`server/cycle_tracking.py`).
**A workout's heart rate (#197)** is `exercise.hr`, a column added as an older store loads (its earlier uploads'
workouts read again from `raw/` once, marked `workout_hr` in `meta`): Health Auto Export's heart rate for the workout
as [`server/hrzones.py`](../server/hrzones.py) packs it, `{"avg", "max", "hist": [[bpm, seconds]]}`. Health Connect's
sessions carry none; their heart rate comes from `samples` in the session's time when the summary is written (an
index `samples_t` on type and time makes that quick). The summary gives each workout's `hr`; the app turns the
seconds at each bpm into minutes in each zone when the page asks, so only those reach the page. The measured maximum
heart rate is the profile setting `person.maxHr` (above), sealed like the other settings.

## What is encrypted

| Table | Encrypted columns |
|---|---|
| `events` | `body`, `detail`, `cost` |
| `series`, `results` | `body` |
| `imports` | `meta`, `note`, `name` |
| `documents` | `path` |
| `uploads` | `manifest` |
| `upload_files` | `path` |
| `jobs` | `message`, `warnings`, `summary`, `labs`, `units` |
| `import_undos` | `entry` |
| `edits` | `target_key`, `other_key`, `value` |
| `same_results` | `a_key`, `b_key`, `value` |
| `journal` | `body` |
| `journal_spots` | `name` |
| `med_reminders` | `body` |
| `med_doses` | `body` |
| `med_entries` | `body` |
| `med_supply` | `body` |
| `family_entries` | `body` |
| `followups` | `body` |
| `visit_preps` | `body` |
| `visit_prep_items` | `body` |
| `records_requests` | `body` |
| `insurance_plans` | `body` |
| `notify_topics` | `topic` |
| `document_text` | `body` |
| `doc_catalog` | `key`, `body` |
| `doc_tags` | `name` |
| `doc_links` | `body` |
| `doc_rules` | `body` |
| `share_links` | `label`, `scope` |
| `cost_marks` | `target_key`, `value` |
| `look_marks` | `value` |
| `csv_maps` | `mapping` |
| `unit_choices` | `value` |
| `cost_plans`, `cost_bills` | `body` |
| `claim_appeals` | `body` |
| `labmaps` | `source`, `target` |
| `labmap_changes` | `value` |
| `oidc_identities` | `name` |
| `settings` | `sealed` |
| `smart_clients` | `secret` |
| `connections` | `patient`, `secret`, `last_error`, `report` |
| `connect_pending` | `verifier` |
| `sync_changes` | `previous` |
| `sync_skipped` | `detail` |
| `sync_removed` | `row` |
| `activity` | `detail` |
| `outside_contacts` | `host` |
| `users` | `totp_secret`, `totp_pending` |
| `meta` | the pepper; the phone app's `phone.password`; off-site copies' `offsite.secret`, `offsite.recovery`, `offsite.keys` and `offsite.hostkey`; the list of documents' folders, `documents.outside` |

The list the start-up check and key rotation use is `FIELDS` in [`server/atrest.py`](../server/atrest.py); keep the
two in step. Every other text column is listed in `PLAIN` in `tests/test_security_refresh.py` with why it holds no
health information, so a new column fails that test until it is in one list or the other (#203). Files the rows point at (documents imported from an export, upload files, previews, imported watch
summaries, the journal's photos) are encrypted on disk too. Not encrypted: usernames and profile names (needed for sign-in and
sorting), and your original exports in `RECORDS_DIR`, which Sanguity only reads.

## What a deletion removes

| Deleted | Also removed (cascade) | Kept |
|---|---|---|
| A profile | memberships, imports with all their rows, documents, uploads and their files, jobs, edits, same-result links, lab-name re-filings, journal entries and their photos, medication reminders, doses and supply settings, cost marks, settings, visit preps and their items, appeals of claims and disputes of bills, calendar feeds, share links, undo history, the documents' catalogue, tags, links and rules, Waiting for you's answers, matched spreadsheet columns and unit choices, its activity and outside contacts; and what the watch receiver keeps for its slot (its database, archived uploads, summary, ECG samples and `cycle.json`), which the receiver deletes when told (#588), unless another profile reads the same slot (a slot a profile deleted before that left, after a week, #593) | the original exports, backups made before (and their off-site copies, #156, until they're deleted: usually up to 12 months with the default off-site settings, longer while old copies can't be pruned, or as the storage's own rule says; copies at a place copies no longer go to, or left there by turning off, stay until deleted at that storage, since Sanguity deletes only where it sends, and the delete-a-profile dialog says so), the app's and the receiver's `before-restore-<time>/` for 30 days (#593, #595) |
| An import (undo) | its events, series, results and documents; its upload's raw files unless another import uses them; the spreadsheet columns its review matched and the unit choices its review made, each unless another import used it since; the corrections an uploaded Sanguity export brought (edits, same-result links, cost marks, Waiting for you's answers, lab-name matches and re-filings, matched spreadsheet columns, unit choices), on records of other imports too, each unless it was changed or decided again since (one saved before 0.4.0 has no note of them, and one loaded with `server.manage import` isn't noted: their undo leaves them) | the profile's other edits, same-result links, Waiting for you's answers, journal entries, medication reminders, doses and supply settings, cost marks, appeals of claims, catalogue rows and links between documents and records (they belong to the profile; a link to a record that's gone is listed as "A record that's no longer here" until a re-import brings it back, #1766; an appeal whose claim is gone lists no claim until a re-import brings it back, #1673) |
| A document added on Documents (Delete, #1400) | its import: the event, the document, its text and its upload's file, and the upload copy that reading its lab results made (which goes when those results are saved; Delete, and undoing its import in Import history, wait while such a read is open and take the copy otherwise); its catalogue row (#1401) and its links to records (`doc_links` of its `doc_hash`, #1766), in the same transaction, unless a record of another import has its key | the corrections other than its corrected title and date (those go with it, #1398); a link to it from another document goes too; the activity log stays as it is: the entries that named it (opening it, its Delete) keep the title they were written with |
| A bill, a plan year, a follow-up, a records request, a medication of the person's own, a journal entry or an appeal of a claim or dispute of a bill (its Delete or Remove, #1766, #1673) | its links to documents (`doc_links` of its `rec_hash`), in the same transaction | the documents it was linked to; a bill's disputes, listed with their bill removed (#1673) |
| An upload | its files and jobs (a job's saved import stays) | the import it became |
| A connection (disconnect) | its tokens, key, patient id and stored resources; its imports too, if chosen; its hosts from "may contact" | the row, as disconnected; its outside contacts, listed as earlier ones |
| A profile's cycle records (#183: Delete all cycle data, or turning cycle tracking off) | the watch receiver's rows, and the records in every upload it archived (rewritten without them), with any database it set aside as unreadable (#1728); `cycle.json` keeps only which deletion was done, until the app has seen it (then it goes, tracking off, #946); what imported Apple Health exports brought (`watch/cycle/`, #223), a waiting preview's, and the uploaded exports themselves, each `export.xml` written again without them (#555; one uploaded while tracking is off is kept without them, and never with sexual activity); the count of them in its import jobs' rows; and the same in the profile's data a restore set aside in `DATA_DIR/before-restore-<time>/` (#1591) | backups made before (and their off-site copies, #156, until they're deleted, as for a profile), exports and visit summaries already downloaded, the phone's own; the phone and watch data a restore set aside (the receiver's `before-restore-<time>/`, `DATA_DIR/watch-restored-<time>/` until it's moved in), for 30 days |
| An account | sessions, devices, passkeys, linked sign-in provider identities, recovery codes, memberships, its own settings, its private visit prep items, its calendar feeds, pending sign-ins | activity, uploads, jobs, journal entries, visit preps it made and visit prep items it shared, lab-name matches and share links it made (their links become `NULL`; such a share link stops working) |
