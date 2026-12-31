# Old installs

One install of each release, so that what reads an old database, its files and its backups stays held to the real
thing when the release itself no longer runs. **Everything in them is made up**: each holds only the release's own
fictional demo ("Demo (fictional)", owned by an account named `fictional` with a random one-time password nobody
kept) and a few rows the tool adds.

| Archive | Release | Schema |
|---|---|---|
| `0.2.0.tar.gz` | v0.2.0 | 59 |
| `0.2.1.tar.gz` | v0.2.1 | 59 |
| `0.3.0.tar.gz` | v0.3.0 | 60 |
| `0.3.7.tar.gz` | v0.3.7 | 63 |
| `0.4.0.tar.gz` | v0.4.0 | 78 |
| `0.4.2.tar.gz` | v0.4.2 | 78 |

## In each

- `data/`: the data folder, the database (`sanguity.db`, vacuumed, so it has no free pages, and with no `-wal` left
  beside it) and the profile's files, sealed as the release sealed them.
- `key`: the key file that opens them. **It is a throwaway**: made at random for this one archive, used nowhere
  else, and public from the day it was committed. Never seal anything real with it.
- `backup/`: one backup of `data/`, made by the release's own code. Those of releases before 0.4.0 carry no seal, so
  a restore of one takes `--unsealed`.
- `about.json`: the tag, the schema, the Python that ran it, the rows of each table, and how many of each the
  release's own code assembled from them.

## What is in the rows

The demo is **cut down** before the release loads it, to keep them small: the long lists keep their ends (the
first and last events of each kind, results of each series and costs, the last doses, two weeks of each watch
measure, a few readings), and every event a link, an appeal, a follow-up or a visit's prep names stays. Every table,
sealed column, kind of file, part of the records and watch measure the release writes from its whole demo is still
there. So these are installs to test formats with, not sizes or long histories.

Then, so that the schema steps that move or rebuild a table have something to lose, the tool adds made-up rows with
the release's own functions: a renamed, a hidden and a merged event; a match of a made-up lab name; a share link; an
upload still being sent, one waiting in review and one that failed; a backup run from the page (its file is not the
one packed); draft questions (before 0.4.0, whose visit prep took them over); a second account `fictional-two` with
two-factor sign-in and one session, whose address and browser read `testclient`; and, before 0.4.0, a change to
cycle tracking in the activity log. The test lists the tables, sealed columns and kinds of file each release must
hold.

What is still empty, so a schema step or a reader is **not** tested on it here:

Tables with no row:

- 0.2.0 and 0.2.1: `calendar_feeds`, `connect_pending`, `connections`, `cost_bills`, `cost_marks`, `cost_plans`,
  `document_text`, `family_entries`, `followups`, `import_undos`, `insurance_plans`, `journal`, `journal_photos`,
  `journal_spots`, `med_doses`, `med_entries`, `med_reminders`, `notify_optins`, `notify_sent`, `notify_topics`,
  `oidc_identities`, `outside_contacts`, `passkeys`, `records_requests`, `same_results`, `signin_failures`,
  `smart_clients`, `sync_changes`, `sync_removed`, `sync_skipped`.
- 0.3.0 and 0.3.7: `calendar_feeds`, `connect_pending`, `connections`, `cost_bills`, `cost_marks`, `cost_plans`,
  `document_text`, `family_entries`, `followups`, `import_undos`, `insurance_plans`, `journal`, `journal_photos`,
  `journal_spots`, `latest_seen`, `med_entries`, `notify_optins`, `notify_sent`, `notify_topics`, `oidc_identities`,
  `outside_contacts`, `passkeys`, `records_requests`, `same_results`, `signin_failures`, `smart_clients`,
  `sync_changes`, `sync_removed`, `sync_skipped`.
- 0.4.0 and 0.4.2: `calendar_feeds`, `connect_pending`, `connections`, `cost_marks`, `csv_maps`, `document_text`,
  `import_undos`, `journal_spots`, `latest_seen`, `look_marks`, `notify_optins`, `notify_sent`, `notify_topics`,
  `offsite_copies`, `offsite_runs`, `oidc_identities`, `outside_contacts`, `passkeys`, `same_results`,
  `signin_failures`, `smart_clients`, `sync_changes`, `sync_removed`, `sync_skipped`, `unit_choices`, `update_runs`.

Columns of `atrest.FIELDS` with no sealed value:

- 0.2.0 and 0.2.1: `connect_pending.verifier`, `connections.last_error`, `connections.patient`,
  `connections.report`, `connections.secret`, `cost_bills.body`, `cost_marks.target_key`, `cost_marks.value`,
  `cost_plans.body`, `document_text.body`, `family_entries.body`, `followups.body`, `import_undos.entry`,
  `imports.name`, `imports.note`, `insurance_plans.body`, `jobs.labs`, `journal.body`, `journal_spots.name`,
  `med_doses.body`, `med_entries.body`, `med_reminders.body`, `notify_topics.topic`, `oidc_identities.name`,
  `outside_contacts.host`, `records_requests.body`, `same_results.a_key`, `same_results.b_key`,
  `same_results.value`, `smart_clients.secret`, `sync_changes.previous`, `sync_removed.row`, `sync_skipped.detail`,
  `users.totp_pending`.
- 0.3.0 and 0.3.7: `connect_pending.verifier`, `connections.last_error`, `connections.patient`,
  `connections.report`, `connections.secret`, `cost_bills.body`, `cost_marks.target_key`, `cost_marks.value`,
  `cost_plans.body`, `document_text.body`, `family_entries.body`, `followups.body`, `import_undos.entry`,
  `imports.name`, `imports.note`, `insurance_plans.body`, `jobs.labs`, `journal.body`, `journal_spots.name`,
  `med_entries.body`, `notify_topics.topic`, `oidc_identities.name`, `outside_contacts.host`,
  `records_requests.body`, `same_results.a_key`, `same_results.b_key`, `same_results.value`, `smart_clients.secret`,
  `sync_changes.previous`, `sync_removed.row`, `sync_skipped.detail`, `users.totp_pending`.
- 0.4.0 and 0.4.2: `connect_pending.verifier`, `connections.last_error`, `connections.patient`, `connections.report`,
  `connections.secret`, `cost_marks.target_key`, `cost_marks.value`, `csv_maps.mapping`, `document_text.body`,
  `import_undos.entry`, `imports.name`, `imports.note`, `jobs.labs`, `jobs.units`, `journal_spots.name`,
  `look_marks.value`, `notify_topics.topic`, `oidc_identities.name`, `outside_contacts.host`, `same_results.a_key`,
  `same_results.b_key`, `same_results.value`, `smart_clients.secret`, `sync_changes.previous`, `sync_removed.row`,
  `sync_skipped.detail`, `unit_choices.value`, `users.totp_pending`.

## Reading them

- The paths rows keep (each document's file, the profile's watch summary) are under `/data`, as a Docker install has
  them. So a recording of one must put its copy at `/data`, or rewrite those paths in the copy.
- The times in the rows, in the backup's name and in its manifest are the real ones of the day each was made, to the
  second (UTC). The demo's dates are counted back from that day.
- No tar or gzip header, in the archive or in the backup inside it, holds an owner, a group, a name or a time.

## How they were made

    python3 -I -B tools/recorder/old_installs.py --tag v0.3.0 --out tests/fixtures/old-installs/0.3.0.tar.gz

The tool takes the tag's code with `git archive` and runs it in a temporary folder with a cleaned environment, a
temporary folder of its own and network calls refused (the demo generator, a process of its own, has no network
code). It needs today's packages (`requirements.txt`) and `httpx` (`requirements-dev.txt`), for the sign-in. It cuts
what the generator wrote, rewrites the rows' paths to `/data` and zeroes the headers; the rest is as the release
wrote it.

They are **not repeatable** (a new key, the day's demo and random ids each time), so they were made once and are
kept, and the test pins each one's SHA-256. Don't make one again unless what it should hold has changed. Before
committing a new one, open all of it (every file, the backup's too, and every sealed value), see that nothing of the
machine or its people is in it, and write its sum in the test.

`tests/test_recorder_old.py` checks each: today's code opens a copy, brings it to today's schema, opens every sealed
file, finds as many of everything as the release did and keeps what a schema step moves; and its backup restores to
the same records.
