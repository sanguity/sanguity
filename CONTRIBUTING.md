# Contributing to Sanguity

Thanks for helping. Sanguity holds people's medical records, so a few rules below are firm; the rest is ordinary
open-source practice. Questions are welcome as issues.

- **An export from your portal doesn't import?** Open a [portal-support issue](https://github.com/sanguity/sanguity/issues/new?template=portal-export.yml)
  with an anonymised sample: `tools/anonymise.py` makes one, and [docs/anonymising-exports.md](docs/anonymising-exports.md)
  says what it catches, what it doesn't, and what to check before you share it. **Never attach real records to an
  issue or pull request.**
- **A security problem?** Don't open an issue: see [SECURITY.md](SECURITY.md).
- **A bug or an idea?** Use the [bug report](https://github.com/sanguity/sanguity/issues/new?template=bug-report.yml)
  or [feature request](https://github.com/sanguity/sanguity/issues/new?template=feature-request.yml) form. For a bug,
  attach the diagnostic report from **Settings → You → Report a problem**; its Open an issue on GitHub fills in the
  version.
- **Want to send code?** [Importers](#writing-an-importer),
  [condition presets](#adding-a-condition-to-the-dashboard-presets),
  [lab names and spellings](#adding-a-lab-a-spelling-or-a-code-to-lab-aliasesjson),
  ["What is this test?" pages](#adding-a-what-is-this-test-page) and
  [explanations](#adding-an-explanation) are welcome as pull requests. For anything else, a
  small fix too, ask in the issue first and wait for a maintainer's yes.

## Set up with the demo data

You need Python 3.12 or later. Everything runs on the **fictional demo data**; you never need real records to
develop.

Fork the repository on GitHub (**Fork**, top right), then clone your fork and add this one as `upstream`, to stay
current with it:

```sh
git clone https://github.com/<your-name>/sanguity.git && cd sanguity
git remote add upstream https://github.com/sanguity/sanguity.git   # later: git fetch upstream && git rebase upstream/dev
pip install --require-hashes -r requirements-dev.txt && playwright install chromium   # exact, hash-checked versions
python3 -I demo/generate.py dev-data/build --watch dev-data/watch                       # fictional demo data
SANGUITY_DATA=dev-data SANGUITY_KEY_FILE=dev-keys/data_key SANGUITY_RECORDS=dev-data/records \
  SANGUITY_WATCH_FILE=dev-data/watch/daily.json SANGUITY_SERVE_STATIC=1 HOST=127.0.0.1 PORT=8000 python3 -m server
```

This serves `www/` as it is. The published image sends its scripts and stylesheets with every comment blanked (`tools/slim.py`, each line and column kept), so a line number from an install's console is the source's at that release. It also joins each app page's scripts into four or five files (`tools/join.py`): a joined file's first line says at which of its lines each script starts. `python3 tests/browser_check.py --part smoke --slim` loads the pages that way. A page's deferred scripts stay one run of `<script src="js/name.js" defer></script>`, each file starts with `"use strict";` and no two scripts of a page declare the same name (`tests/test_join.py`); one that can leave the page as it loads is named in the tool's `LEAVES`.

Open `http://127.0.0.1:8000/` and enter the setup code from the output to create the first account; it owns the
demo records. `dev-data/` and `dev-keys/` are ignored by git. To try a branch beside a real install instead, see
"Testing a branch beside your real install" in the [README](README.md#testing-a-branch-beside-your-real-install).

To try roles and sharing, `tools/app_test_accounts.py` makes the accounts the demo seed doesn't, after the seed and
before or while the app runs: an admin, a member (editor) and a viewer, each with a one-time password, a second
profile, a share link and a phone (watch) secret, and prints them all (the share link as its path, `/share.html#…`):

```sh
python3 -I tools/app_test_accounts.py dev-data      # [--key-file F] [--records DIR] [--watch-file F]
```

It takes the other three `SANGUITY_*` paths from the data folder as above (the key at `dev-keys/…/data_key`, the
records and the watch summary inside it), so they needn't be repeated; a data folder outside `dev-data/` needs
`--key-file`. Run again, it says what's there and makes nothing twice; a password, a link or a secret is shown only
when it's made, so seed again for new ones. For the app test's throwaway install (`.proofmark.toml`, `[app_test]`),
run it on `dev-data/app-test` after its seed. For anything else, `python3 -m server.manage` takes the same four `SANGUITY_*` variables
as the server (without them it looks in `/data`).

## Run the tests

CI ([`.github/workflows/check.yml`](.github/workflows/check.yml)) runs all of these on every pull request that can
affect them: a pull request that changes only documentation (changelog fragments included) runs just the changelog
check, one that changes only the install templates (`deploy/`) just the templates job, and one that changes only tests
or `tools/` skips the image jobs ([`.github/scripts/changes.py`](.github/scripts/changes.py) has the rules). Pushes to `main` and `dev`, releases and
changes to CI itself run every job.

A pull request's browser check, and a push to `dev`'s or `main`'s, is its quick `smoke` part (under a minute: every tab and page
renders at 1400 and 375 px, axe-core in light and dark, the drawer, no script errors). The whole check, every part of
the browser check and the performance budgets, runs nightly on `dev` (a failure opens a "Nightly check failed" issue), on a
release, on a pull request that changes `tests/browser_check.py` or CI, and on any pull request labelled `full-ci`:
add the label when a change reaches deep into a flow (imports, connections, sharing, settings) and you want it
checked before the merge. The label counts while it's on: a run after it's removed is a pull request's usual one.

The unit tests are plain scripts (`unittest`, no pytest), each run as its own process, one file at a time:
`/opt/venv/bin/python3 tests/test_x.py` (or `python tests/test_x.py`). Pointing pytest at the folder, or running
several files in one process, isn't how they're written to run. Run them before you push:

```sh
python tests/test_api.py               # sign-in, sessions, roles, sharing, documents
python tests/test_uploads.py           # who may upload, refused paths and zips, limits, encryption, export
python tests/test_jobs.py              # background imports: format detection, failed imports leave nothing
python tests/test_preview.py           # import preview: duplicates, overlaps, cancel
python tests/test_look.py              # Waiting for you: what's listed, counted, refused and answered (The date is right; Not the same for a visit twice; results in a unit Sanguity can't convert and unit choices; LOOK-1's and LOOK-2's upgrades; matched columns) (needs-a-look)
python tests/test_manual.py            # lab results typed in
python tests/test_watch_store.py       # imported watch data
python tests/test_glucose.py           # blood glucose from the phone apps: meters, CGMs, time in ranges
python tests/test_cycle.py             # cycle tracking, opt-in: off keeps nothing, owners only, deletion (#183)
python tests/test_ecg.py               # ECGs and irregular rhythm notifications: the same from an export and the phone (#182)
python tests/test_receiver_activity.py # respiratory rate, VO2 max, heart rate zones on workouts (#226, #197)
python tests/test_receiver_protocol.py # the phone receiver against the Life Dashboard Protocol's checker, release 1.4.0 (tests/protocol/, #1701)
python tests/test_import_history.py    # import history and undo
python tests/test_ids.py               # ids never given again: a deleted profile's phone data, stale pages, views (#588)
python tests/test_edits.py             # corrections made in the app
python tests/test_recategorize.py      # chart activity and recategorizing: contact, billing codes named, rules (#236, #237)
python tests/test_milestones.py        # milestones and workout rules on the Settings page
python tests/test_lab_mapping.py       # matching unknown lab names
python tests/test_lab_aliases_change.py # a new spelling or code in lab-aliases.json: choices kept, re-uploads found (#1337)
python tests/test_summary.py           # the visit summary PDF: its sections, the prep section, the old id, another's private items never printed
python tests/test_lab_day_pdf.py       # a PDF of one day's lab results (#1258)
python tests/test_emergency.py         # the emergency card (#1126, #1162, #1697)
python tests/test_keydocs.py           # key documents (#1135)
python tests/test_documents.py      # the Documents page: what's listed, named, found (#1399)
python tests/test_documents_add.py  # adding documents, already here, delete (#1400)
python tests/test_doc_catalog.py   # the documents' catalogue, tags, Key documents' move (#1401)
python tests/test_doc_links.py      # documents linked to records and records to documents (#1766)
python tests/test_doc_rules.py      # document rules and suggestions from a document's text (#1402)
python tests/test_upload_aside.py   # files an upload's read sets aside, added as documents (#1863)
python tests/test_person.py            # About this person: birth date, sex for ranges, height history (#194)
python tests/test_export.py            # Export everything loaded elsewhere: corrections, journal, doses back, undoable (#589); visit prep, Only me items for the uploader alone (#1668)
python tests/test_fhir_export.py       # Export as FHIR: read back into the same records, valid against the R4 schema (#205)
python tests/test_insurance.py         # insurance cards: plans, card photos, roles, share links only when ticked, export (#1137)
python tests/test_med_log.py           # the medication log: doses logged, counted, kept, shared only when ticked (#235)
python tests/test_supply.py           # refill running low: the count from fills, schedules and doses logged; the supply settings' table (step SUP), sealed, kept by key, and the days-before setting; the routes: read by every member, set by owners and editors, logged without the medication; Remind me's calendar event and its words (#1667)
python tests/test_household.py        # Household: today across the profiles you look after, only those (#1669)
python tests/test_visitprep.py        # visit prep: the tables, who sees which items, status, references, the routes and who may write what, the page's reading of them, moved drafts and their first change, what may be pulled in since the last visit, after the visit (asked, answers, the visit matched, carried, follow-ups, done), a prep whose appointment left the records (moved or removed), what the summary prints, and export and restore (#1668)
python tests/test_whats_new.py        # what's new since the last import: step NEWS, each account's own marker, what others' imports brought and the results their report flags, the count Household reads, the routes (#1670)
python tests/test_appeals.py          # appeals of claims: the rules and their sources, the dates, kept with the records by key, the routes, documents, export, the insurance card's Appeal rules, and the page's words (PageReads), the calendar feed and each person's Show choice (Feed), and disputes of bills (BillRules, Disputes) (#1673)
python tests/test_scan_labs.py        # scanned lab reports: lines with their places on the page, read again (#1672); CI's Docker job adds RealTesseract and RealTesseractJob (real Tesseract: each result exact, marked or listed, none wrong unmarked)
python tests/test_growth.py            # BMI (#195), and the growth charts' tables against published percentiles (#196)
python tests/test_condition_presets.py # dashboard presets by condition: the definitions file, matching, children (#186)
python tests/test_lab_test_pages.py    # "What is this test?" links: the table's addresses and hosts, coverage, the route (#163)
python tests/test_explanations.py      # what records mean: the file, its wording lint, the route (#1520)
python tests/test_repairs.py           # start-up repairs of older records: finished past a record that can't be read, nothing changed at a second start, undo as before (#1068)
python tests/test_ready.py             # whether the install says it's ready for 0.5.0: the repairs still owed, what was left, the same in Settings and on the command line (#1068)
python tests/test_watch_keys.py        # a phone upload secret whose row can't be read: kept in the receiver's file, ended with its maker's access, logged and counted (#1068)
python tests/test_backups.py           # backups in Admin: schedule, pruning, late warning, restore check
python tests/test_offsite.py           # off-site backups (#156): sealing core, phrase, envelope, retention, tables and settings
python tests/test_offsite_s3.py        # off-site S3 target (#156): signing, parts, lock, listings, a fake S3
python tests/test_offsite_jobs.py      # off-site thread (#156): send, envelope, lease, prune, check, fetch, manage
python tests/test_offsite_routes.py    # off-site routes and page (#156): admin only, fresh check, phrase, runs, no leaks
python tests/test_offsite_recover.py   # off-site recovery (#156): setup.py recover-offsite, key file, copies, no leaks
python tests/test_error_codes.py       # named errors: a refusal has a code beside its words, listed once, and the pages go by it, not by a sentence (#2172)
python tests/test_security_refresh.py  # the security review's checks: each route's access, columns encrypted or plain
python tests/test_sharing_port.py      # the sharing port (#1339): only share links and calendar feeds answer there
python tests/test_demo_mode.py         # public demo mode (#1176): route verdicts, refusals, a database that can't be written, the visitor, the start checks, no outside contact, the limits
python tests/test_phone_off.py         # phone mode off, as on every server: what's shared with the phone app answers, stores and logs as before
python tests/test_server_unchanged.py  # what only the phone app does differently, asked both ways: a server's answer is the one it gave before
python tests/test_phone_mode.py        # phone mode, the engine inside the phone app: only a caller in its own process is answered, on a few routes, the start checks, no outside contact
python tests/test_phone_key.py         # phone mode's key, handed over by the app: no key file, a missing or wrong one stops the start; the copy before an update
python tests/test_phone_backup.py      # the phone app's backup: one encrypted file that opens on its own or with its password, whole or not there; when it's asked for
python tests/test_phone_restore.py     # the phone app's backup restored: everything or nothing, whatever the file, wherever the phone stops it; its data folder at another path
python tests/test_phone_meds.py        # the phone app's Medications: the same rows, words and today's doses as the page's own code gives; a dose logged once, taken back
python tests/test_phone_reminders.py   # the phone app's reminders: the next moments a dose is due over all profiles, across the clocks' changes, by the rule of a server's own notifications
python tests/test_phone_zones.py       # the phone app after a flight: a dose logged in another time zone counts at the moment it was taken, the same on Today, in the week and for the reminders
python tests/test_phone_zones_walk.py  # doses, flights and changes of the schedule in any order: none asked for again too soon, none silent, every answer the same
python tests/test_phone_schedule.py    # the phone app's schedules: the form filled in, refused and sent as the page's own code does; a line added once, changed, paused, removed
python tests/test_phone_taking.py      # Stopped taking and Started again in the phone app, for a file's medication: offered and saved as on the page, followed at once, each undone
python tests/test_series.py            # one person's lab series, ready to show: the same as the page's own code gives, on every sample and ten years
python tests/test_handed.py            # a file handed over open, as the phone app's reader has it: every importer reads it as it reads a path, and none opens a path itself
python tests/test_phone_reader.py      # the phone app's file reader: the same records as the self-hosted app's, nothing of the app's given to it, and nothing it says taken as it is
python tests/test_phone_timeline.py    # the phone app's Timeline and one record in words: the same as the page's own code gives; its search, and the corrections made there
python tests/test_phone_labs.py        # the phone app's Labs and a lab's page: the same rows, order, changes, ranges, chart and explanation as the page's own code gives
python tests/test_phone_add.py         # files added in the phone app: one import, nothing left of it whatever stops it, one read at a time; its corrections and choices undone in any order
python tests/test_phone_review.py      # the review of an import in the phone app: all that a file brings and changes said in words, nothing kept before Add, only what was shown saved
python tests/test_phone_file.py        # what a file may hold on a phone: one the app couldn't show is refused at its review, and nothing of it is kept
python tests/test_phone_undo.py        # undo in the phone app: every table and file as before, but for what the person changed since; never stuck
python tests/test_phone_undo_walk.py   # imports, renames, schedules and undos in the phone app in any order: no schedule reminds for another medication, none starts or stops unsaid
python tests/test_phone_overview.py    # the phone app's Overview: the same headline, latest draw and labs outside their range as the page's own code gives; what can't be judged said so
python tests/test_phone_documents.py   # the phone app's Documents: the same list, search and details as the page's own code gives; a page only as a picture that's checked, a copy gone when it's done with
python tests/test_phone_type.py        # results and visits typed in on the phone: said in words as they're kept, a slip caught or said first, each on the lab its name is
python tests/test_phone_more.py        # the phone app's More: what was changed and its undo, what has no screen, the profile and its removal; its export, whole or as far as it can be read, what's missing said, and nothing left of it; one damaged record closes no way out
python tests/test_phone_steady.py      # the phone app when something is wrong or it's elsewhere: a damaged database, another time zone, one damaged row, what's logged
python tests/test_phone_activity.py    # activity data in the phone app that's damaged, cut short, gone or can't be read: the app opens, and the rest of it works
python tests/test_phone_full.py        # the phone app with no room at all: said to be full, never damaged, and never that nothing was saved where something was
python tests/test_phone_big.py         # the phone app with a big file: the rest of it never waits long for what's done with one
python tests/test_phone_losses.py      # the phone app's whole starts on a database that lost some of what it had: nothing deleted by what it says, no start stopped by damaged records, and a removal that says what stays
python tests/test_phone_move.py        # a whole profile brought to the phone: the same records, settings and watch data there and back; only into a profile without records, and never someone else's unasked
python tests/test_phone_words.py       # scans in the phone app: kept as one document or not at all; words read in the background, never in the way of an import, and checked
python tests/test_phone_keep.py        # a photo or a PDF that holds no records in the phone app: waits to be kept as a document, kept whole or not at all, and undone
python tests/test_phone_left.py        # what an import in the phone app leaves unread: every importer's fixtures, alone and mixed; named only where nothing was read of it, and no data left out of an export
python tests/test_diagnostic.py        # the diagnostic report (#1118): typed fields only, every install setting classified
python tests/test_doc_places.py        # the places of the app the docs and templates name exist (#1173)
python -m unittest discover -s tests -p "test_importer*.py" -v   # the registry and every importer's fixtures
python tests/test_pycompat_data.py     # the tool that writes the tables of what Python does (tools/pycompat_data.py)
python -m unittest discover -s tests -p "test_table_*.py"   # each of those tables, which the Rust is held to
python tests/test_import_speed.py      # the measure of the Rust lab spreadsheet reader against the server's: an answer that differs is never measured
python tests/test_recorder_canon.py    # the reference recorder's canonical form, what a second writer matches (tools/recorder/README.md)
python tests/test_anonymise.py         # tools/anonymise.py: every fixture's copy imports the same, nothing of it left
python tests/test_css_tokens.py        # no new raw colours, px font sizes, radii, shadows or script styles (#252)
python tests/test_palette.py           # the kinds' colours: eight at most, through the palette checks in light and dark (#301)
python tests/test_drawer_guard.py      # the drawer closes or draws anew only through its guard: words typed asked about first (#771, #1354)
python tests/test_firm_rules.py        # firm rules: no markup from strings in www/js, XML and pickles only through the hardened readers (#1341)
python tests/test_qr.py                # the QR encoder (www/js/qr.js, in node) against known vectors, read back (#284)
python tests/test_cardcrop.py          # an insurance card found and straightened in fixture photos (www/js/cardcrop.js, in node, #1168)
python tests/test_browser_parts.py     # each part of the browser check imports what it uses, so it runs alone;
                                       # and the replay's choice of checks (--checks, --until)
python tests/browser_check.py          # headless browser: every tab, the drawer, pan/zoom, every page at 375 px,
                                       # axe-core's WCAG 2.2 AA rules and a keyboard walk (docs/accessibility.md);
                                       # --part views for one of its parts, as CI runs each (--parts lists them),
                                       # --part smoke for a pull request's quick check (under a minute), and
                                       # BROWSER_CHECK_FULL=1 for every width of its size sweeps, as CI does nightly
python tests/test_performance.py       # the performance budgets on ten years of fictional records (docs/performance.md)
```

Rust code (`crates/`) has its own tests, run with cargo from `crates/` or one file at a time from the root
([crates/README.md](crates/README.md) has the lints too):

```sh
(cd crates && cargo test --locked --workspace)
python3 tools/run_tests.py crates/pycompat/tests/float_repr.rs
```

A browser check failure that shows only inside a whole part, after what earlier checks left, can be replayed without
running the part. The check functions (`--list-checks` lists them: the functions of `tests/browser_check.py` called with
a signed-in session) take two options; either starts the app, the fixture and the sign-in exactly as a part does,
prints each failure as a whole run does and exits non-zero on any:

```sh
python tests/browser_check.py --checks general_about_check,stage_tag_check   # only these, in this order (seconds)
python tests/browser_check.py --part opening --until general_backups_check  # the part's checks up to this one, then stop
```

To bisect, move `--until` along the part's check functions, then replay the ones before the failure with `--checks` to
find which leaves the state behind. An unknown name is refused with the close matches, and `--until` with a part that
never calls its check names the parts that do.

CI also checks that the Python files compile, the JSON templates parse, `compose.yaml` is valid, the demo data is
the same on every run, and the lock files match `requirements.in`. A second job builds the Docker install and runs
`tests/docker_smoke.py` through nginx, which you can run too:

```sh
docker compose up -d --build && python3 tests/docker_smoke.py --code <setup code from docker compose logs app>
```

A new test file needs adding to the compile step and as its own step in `check.yml`, except importer tests
(`tests/test_importer_<name>.py`) and table tests (`tests/test_table_<name>.py`), which CI finds by themselves. The tests job runs in seven shards at once: mark
the step `if: matrix.shard == N` with the shard whose run is shortest (the job's comment says what's in each, and how
long they take; 4 is the performance budgets', 5 to 7 are the phone app's). `tests/test_ci_changes.py` fails on a test step with no shard.

## Where things live

The README's [Development](README.md#development) section has the map of the repository. The two guides to read
first:

- **[docs/database.md](docs/database.md)**: the database design, with diagrams. Every table, which columns are
  encrypted, and what a deletion removes. A change to the schema (`SCHEMA` in `server/db.py`) is a new numbered
  step, and updates this page.
- **[docs/importers.md](docs/importers.md)**: how to add support for a new export.
- **[docs/connected-sources.md](docs/connected-sources.md)**: connected sources are hidden and off; this says how to turn them on for development.

Rust code (`crates/`) is held to what the Python does by tables that Python writes: `python3 tools/pycompat_data.py
float_repr` makes `crates/pycompat/tests/data/float_repr.tsv`, how `repr` prints floats. Each table has its maker in
`tools/pycompat_tables/` and its test, `tests/test_table_<name>.py`. Never edit a table by hand: change its maker and
run the tool again. [crates/README.md](crates/README.md) says what is in the workspace and its rules.

`python3 tests/test_rust_store.py` passes made-up data folders from the Python server to the Rust data store and back
(it needs cargo and the server's packages, and takes a few minutes). It builds the example it drives,
`crates/store/examples/folder.rs`.

`python3 tools/import_speed.py --code . --rust EXE --out DIR` measures the Rust reader of lab spreadsheets against the
server's (time and memory, every answer compared), with EXE a release build of the `import` example
(`cargo build --release -p records --example import`); CI's figures are against the published image (`import-speed`).

`python3 tests/test_rust_parity.py` runs Python and Rust on the same generated input and passes sealed files from each
to the other (it needs cargo and Python 3.12; `SANGUITY_PARITY_SEED=N` makes the input CI printed: a pull request's is always 17). A new public key
function (`crates/records/src/keys/`, `crates/vault/src/lookup.rs`) needs a line in both `tools/parity.py` and
`crates/records/examples/parity.rs`, or that test fails. `python3 tools/parity.py keys COPY` compares the two over a
stopped copy of a data folder (a real one only with its owner's yes) and prints counts only.

### Writing an importer

An importer is **one Python file** in `server/importers/` plus **a fictional test fixture**; nothing else needs to
change. In short (the guide has the details):

- The module sets `NAME` and `LABEL` and defines `detect(files)`, a quick 0.0 to 1.0 score of how sure it is the
  upload is its format, and `parse(files)`, which returns the records (`events`, `details`, `labs`, `costs`...)
  and any warnings. Copy [`server/importers/sanguity.py`](server/importers/sanguity.py), the smallest one, to start.
- Give events and lab series a stable **source key** wherever you can, so the import preview spots duplicates, a
  later import updates records in place, and corrections made in the app find their event again.
- Treat every upload as hostile, use the standard library where you can, and keep the output deterministic.
- Put sample uploads under `tests/fixtures/importers/<NAME>/`. `tests/test_importers.py` checks the registry picks
  your importer for them and that the output keeps to the contract. Add `tests/test_importer_<name>.py` for edge
  cases.

### Adding a condition to the dashboard presets

Profile → Dashboard → Overview tiles' "Start from a condition" reads [`condition-presets.json`](condition-presets.json): for each
condition, the labs commonly followed for it by LOINC code, most important first, the readings taken at home that go
with it, and the published guideline that says so. To add one ([docs/condition-presets.md](docs/condition-presets.md)
has the details):

- Cite a published guideline accurately (publisher, title, year, an `https://` address), and list its labs by LOINC
  code; name a code `lab-aliases.json` doesn't know in the file's own `labs`, with the spellings labs print.
- Leave `"reviewed": false`: a clinician's review of each definition before it ships is recommended.
- Run `python tests/test_condition_presets.py`: codes and check digits, no lab twice, a source each.
- Where an ICD-10-CM or SNOMED CT code names exactly the condition, list it (`icd10`, `snomed`), and `after` if what's
  followed once it's past is a preset ([docs/condition-presets.md](docs/condition-presets.md)).
- Word it as what's "commonly followed for" the condition, never as a test anyone should have.

### Adding a lab, a spelling or a code to `lab-aliases.json`

[`lab-aliases.json`](lab-aliases.json) is Sanguity's own list of labs: for each, the name its results are charted
under, its LOINC code where there's one, the other spellings reports print (`aliases`, matched case aside), and
`display`, Sanguity's plain name for it (sentence case, the plain name first, the kind of measure in brackets:
"Blasts (absolute)", "Sodium (random urine)"); `panels` puts each lab in the group it's shown under when a report
gives none. Importers name a series by its code first, then by its spelling, so every addition changes how later
imports group results:

- Read each code on [loinc.org](https://loinc.org/search/) before using it: the measure (a count or a percent), the
  specimen and the method must be the lab's. A wrong code merges another test into the chart, and the FHIR export
  sends it. When it can't be confirmed, add the lab without one.
- Add a spelling only when it can mean one test: never a bare "Neutrophils", "Basophils" or "Eosinophils" (a count or
  a percent?), and never a spelling another lab here, a `condition-presets.json` `aka` or a `lab-test-pages.json`
  `aka` already has. A lab `condition-presets.json` names by the same code keeps that file's name.
- Give each new lab its "What is this test?" page (below), or list it in `NO_PAGE` in
  `tests/test_lab_test_pages.py`, and a panel only where it has two or more labs (never "Vitals" or "Other").
- Run `python tests/test_lab_mapping.py` (each spelling and code one lab's, check digits), `test_lab_test_pages.py`,
  `test_condition_presets.py` and the importer tests; regenerate a fixture's `*.expected.json` that changes on
  purpose and name it in the commit. Results already saved keep their names; a choice someone made for a name
  stays theirs (#1337).

### Adding a "What is this test?" page

The link beside a lab on Labs, the heatmap, the Overview's tiles and the drawer (and the "Read more" in a lab's
explanation, explanations.json) comes from [`lab-test-pages.json`](lab-test-pages.json) (#163): reviewed pages, each
with the labs it's about. To add a page or a lab to one:

- Find the test's page on [MedlinePlus](https://medlineplus.gov/lab-tests/) first: its lab test pages
  (`https://medlineplus.gov/lab-tests/<slug>/`), else its Medical Encyclopedia's article about that test
  (`https://medlineplus.gov/ency/article/<number>.htm`). Open it and read it: copy the address exactly as the site
  gives it (never guess a slug), check it's about the test itself (what it measures and why it's done), not about
  what a result means or a condition, and give its title as the page shows it. Another site needs a reason good
  enough to add its host to `HOSTS` in `server/lab_pages.py` and to the file's `sites`.
- List the labs by LOINC code (`"718-7"`), which brings in the names and spellings `lab-aliases.json` and
  `condition-presets.json`'s `labs` give it; a lab `lab-aliases.json` names without a code goes in by that name
  (`"D-Dimer"`). For a test neither file names, add the spellings labs print in the page's `aka`. A lab or spelling
  goes on one page only; a lab with no page simply has no link. A series with a code finds a page by that code alone
  (#1951): one coded otherwise than the page lists (the glucose page lists 2345-7 and 2339-0) gets no link.
- The address is the page's alone: https, no query string or fragment, nothing else added to it.
- Run `python tests/test_lab_test_pages.py`: addresses and hosts, codes and check digits, each lab once, and that the
  demo's and the starter conditions' labs each have a page.

### Adding an explanation

[`explanations.json`](explanations.json) (#1520) holds the built-in plain-language explanations for labs, panels,
units and words on the page (`results`, `costs`, `records`). Labs are keyed as `lab-test-pages.json` keys them
(through `server/lab_keys.py`): by LOINC code with a valid check digit, else by a `lab-aliases.json` name that has no code, with `aka`
for other spellings. Nothing is fetched at run time; the `checked` addresses stay in the file for reviewers and are
never shown as links.

- **Allowed sources** (set `source` and keep the credit accurate):
  - **MedlinePlus** (`medlineplus`): MedlinePlus's own pages (medical tests and health topics); **not**
    `medlineplus.gov/ency/` (the A.D.A.M. Medical Encyclopedia), drug monographs or, except for how a unit is read,
    "What do the results mean?".
  - **National Cancer Institute** (`nci`, `cancer.gov`): free of copyright unless noted; credit NCI.
  - **CDC** (`cdc`, `cdc.gov`): public-domain U.S. government work; credit the CDC.
  - **Sanguity** (`sanguity`): original plain-language text written for Sanguity (`"Written for Sanguity"`), such as
    units, app wording, and US insurance terms.
- **Sources not to copy:** **Lab Tests Online** / testing.com (copyrighted by AACC and the Association for Laboratory
  Medicine), **A.D.A.M.** (encyclopedia and drug monographs), **Mayo Clinic**, **Cleveland Clinic**, **UpToDate**, and
  **Wikipedia** (CC BY-SA). **HealthCare.gov** (and CMS glossaries) may be consulted as a reference for US insurance
  terms only — never copy verbatim; rewrite in your own words and credit `"Written for Sanguity"`. **LOINC Consumer
  Names** are not copied either: LOINC is used as keys only.
- **Style rules and wording lint:** Plain English, sentence case, third person, no markup or URLs (`<`, `>`, `&`,
  quotation marks, `http`, `www.`), and within each section's length limits (`measures`: up to 3 sentences and 350
  characters; `why`: up to 2 sentences and 250 characters; panels and terms: up to 3 sentences and 350 characters;
  units: `says` starting lower-case, up to 60 characters, without a full stop, `text` 1 sentence up to 160 characters). Say what
  a test measures and why it is commonly done, or what a word means — never what a value, flag or change means for a
  person, never a reference range or cut-off, and never advice. Run `python3 -m server.explanations [FILE]` on a draft
  and `python tests/test_explanations.py` before pushing.
- **How `allow` works:** An entry may include `"allow": {"<field>": ["<phrase>"]}` only to pass a single refused
  verdict word inside a legitimate name or fixed phrase (such as `"high-density"` or `"Mean corpuscular volume"`).
  Each allowed phrase applies to that one field alone, must include a non-filler word of 3 or more letters beside the
  verdict word, and is rejected if it contains advice, any digit or `NUMBER_WORDS`, or result words (`_RESULT_WORDS`:
  `result`, `results`, `value`, `values`, `level`, `levels`, `reading`, `readings`, `number`, `numbers`, `score`,
  `is`, `are`, `was`, `were`, `seems`, `seem`, `looks`, `look`, `appears`). Advice, numbers (outside listed
  `NAME_TOKENS`, or for units the number words in `UNIT_NUMBER_WORDS` — never digits or `%`), and verdict adverbs are
  never bypassed by `allow`. Never
  use `allow` to get clinical interpretation or safety-relevant wording past the lint.
- **Second reviewer:** Every entry must be checked by someone other than the writer against the pages in its
  `checked` list (1 to 3 `https://` addresses for labs and panels, 0 to 3 for units and terms, on `medlineplus.gov`,
  `cancer.gov`, `cdc.gov`, `nih.gov`, `healthcare.gov` or `cms.gov` — or a subdomain of one; `CHECK_HOSTS` in
  `server/explanations.py` — with no query string, fragment, port or user name). Name
  the second reviewer in the pull request.
- **Clinician review (`reviewed`):** Leave `"reviewed": false` on new lab and panel entries; the app displays
  `"Not reviewed by a clinician yet."` until a clinician reviews the entry. Flipping `reviewed` to `true` happens per
  entry in a clinician-review pull request once that entry has been reviewed.

### Giving a lab Sanguity's name for it

A lab in [`lab-aliases.json`](lab-aliases.json) can have a `display`: the name Labs, the drawer, Settings, the visit
summary, a lab day's PDF and share links show for a series named exactly as the lab is there, unless the person
renamed it (#1332). It is only what people read: the lab's name in the file stays its key, and nothing is matched or
grouped by it.

- Sentence case, the test's plain name first, the kind of measure or specimen in brackets: "Neutrophils (absolute)",
  "Eosinophils (%)", "Bilirubin (total)", "eGFR (CKD-EPI)". Keep the short names everyone uses as they are (ALT, WBC,
  TSH): a lab whose name already reads well needs none.
- Plain ASCII (the PDFs are Windows-1252), and never another lab's name or spelling in the file.
- Run `python tests/test_lab_mapping.py`, which checks each one.

A lab the file doesn't know is shown tidied instead (#1334, `common.tidy_lab_name`, on the server only): a few
rules that keep what a name means, its capitals recased as the page's `panelName` recases a panel's.
[`tests/fixtures/lab-name-tidy.json`](tests/fixtures/lab-name-tidy.json) pins both: a change to the rules, to
`panelName` or its `LAB_WORDS` (www/js/util-app.js) or to their Python port (`common.panel_name`) comes with vectors
there, and `python tests/test_lab_mapping.py` and `tests/browser_check.py` run them.

A page that says a lab's name in the records beside the name it's shown by asks whether the person renamed it
(`labRenamed` in www/js/util-app.js, `common.renamed` on the server), never `nice(n) !== n`: Sanguity's name isn't a
rename, and most labs have one (#1335); an entry in `labNicknames` is, unless it reads as the name in the records or
as Sanguity's name for the lab, as the defaults' do (both sides take the records' `labNames`: `labRenamed(n, nick,
built)`, `common.renamed(name, nick, shown)`). Only the lab's panel, the rename form, the drawer, the palette's
search and the lab suggestions (Settings' "Find or add a lab", `#labShown`; the visit summary's, `#sumLabs`) say the
name in the records beside Sanguity's name too, and none says it where it differs only in letter case or punctuation
(`looseSame`). Both sides take a name for blank as JavaScript's `String.trim` does (`ownText`, `common._name_text`).
A test probe reads a tile's lab from its `data-lab`, never from its tip, which only a rename has.

## Rules this project keeps

- **Fictional data only, never real records.** Not in fixtures, screenshots, tests, issues, pull requests or commit
  messages. Fixtures and the demo use made-up people, providers, dates and values; anything derived from a real
  export has every name, date, ID and number changed. `.gitignore` keeps health-data file types out everywhere
  except `tests/fixtures/`, so whatever is there must be fictional.
- **Hash-checked dependencies, regenerated with uv.** Don't edit `requirements.txt` or `requirements-dev.txt` by
  hand. Change `requirements.in` (or `requirements-dev.in`) and regenerate the lock with the `uv pip compile`
  command written at the top of `requirements.in`. CI fails if a lock doesn't match. New dependencies need a good
  reason: importers in particular should use the standard library.
- **Strict Content Security Policy: no inline script.** Pages load scripts only from `www/js/` (`script-src
  'self'`): no `<script>` blocks, no `onclick="..."` attributes, no `eval`. Build markup with the `el()` helper
  and `textContent`, never from a string (`innerHTML` and the like: `tests/test_firm_rules.py` fails on them). The
  browser check fails on any CSP violation.
  The policy is in `nginx.conf` and `server/main.py` (`PAGE_CSP`); a test keeps the two the same.
- **Encrypt anything health-related.** Records, document names, settings, uploaded files and secrets are stored
  encrypted with the data key (`crypto.enc`, AES-256-GCM), in the database and on disk. A new column or file that
  holds anything about someone's health is encrypted too; only ids, timestamps, states and counts stay plain.
  [docs/database.md](docs/database.md#what-is-encrypted) lists what is. CI checks that no demo text is readable on
  disk, and `tests/test_security_refresh.py` that every new text column is either in `atrest.FIELDS` or listed as
  plain on purpose.
- **Every route says who may call it.** A new API route needs its session dependency (`user`, `admin`, ...) and, on a
  profile, a `need()` with the least role; `tests/test_security_refresh.py` lists every route and fails until the
  new one is added there and to [docs/security-review.md](docs/security-review.md#who-can-reach-what), and its verdict
  in demo mode (`server/route_policy.py` `DEMO`: a viewer's read is ALLOW, a write a viewer can make READ_ONLY, admin,
  editor and owner routes HIDDEN); `tests/test_demo_mode.py` fails until it has one.
  On the sharing port (#1339) a new route answers nowhere: `route_policy.SHARING` is deny by default, and a key added
  there puts a route on the internet, so it needs the security review's sign-off.
- **No outside requests.** Sanguity makes none and has no telemetry; a feature that needs one is opt-in, and goes
  through `server/net.py`: in the tests that guard the network (`tests/netguard.py`), a connection the app's code
  makes around it is refused, even to a test server.
- **XML, pickles and code from strings only where they're safe.** XML is parsed only by the importers' hardened
  readers (C-CDA's `load_bytes`, OFX 2's `_ofx.read_xml`, Apple Health's), a pickle read only by `server/sandbox.py`'s
  restricted unpickler, and nothing runs a shell (`shell=True`, `os.system`), `eval`, `exec` or YAML.
  `tests/test_firm_rules.py` holds these and the scripts' no markup from strings, each exception listed there with its
  reason. **When a review finds the same kind of bug twice, its pattern is added to that test.**
- **Not medical advice.** Sanguity shows what the records say. It doesn't diagnose, interpret or recommend, and
  its wording shouldn't either.

## Branches

- **`main`** is the latest release, so its README and docs match what people install. Only a release (a
  pull request from `dev`) or a fix to the release (a branch named `hotfix/...`) goes into it; CI refuses any other
  pull request into `main`.
- **`dev`** is where the next release is built: every pull request targets it, the nightly check runs on it, and
  Dependabot's updates go to it.
  A pull request's "Closes #N" (or Fixes, Resolves) closes those issues when it merges into `dev`
  (`.github/workflows/close-on-dev.yml`; GitHub itself only does it for the default branch).
- **A hotfix:** branch `hotfix/...` from `main`, pull request into `main` (with its changelog fragment, folded as
  below before the tag), tag the patch release, then merge `main` back into `dev`.

## Recording a change in the changelog

Every change adds a fragment, never a line in CHANGELOG.md: a file of its own in [`changelog.d/`](changelog.d/README.md),
named `<n>.<section>.md` after its issue (or pull request) and the section it goes under (`added`, `changed`,
`removed`, `fixed`, `security`, `upgrade`). Its text is exactly what goes under that heading, wrapped as the
changelog's entries are. For example, `changelog.d/1234.fixed.md`:

```markdown
- Sources → Phone and watch: the live check for an upload now runs every 5 seconds whenever the setup steps are
  open (#1234).
```

A second entry of the same section for the same issue is `1234-2.fixed.md`; an `upgrade` fragment is what to do when
upgrading, as the Upgrade notes say it. Because each pull request writes its own file, no two of them conflict over
CHANGELOG.md, and an entry is changed later by editing its file. `## [Unreleased]` stays empty between releases: the
changelog check (`python3 .github/scripts/changelog.py check`, in CI) fails on a line under it, and on a fragment that
is misnamed, empty, holds a heading or a blank line inside a list. `python3 .github/scripts/changelog.py unreleased`
prints the next release's section as the fragments make it: the sections in the changelog's order, each one's entries
in number order.

## Making a release

On `dev`: set `docker/update.json` for this release (below), `python3 .github/scripts/changelog.py fold X.Y.Z` and the templates' version; then a pull request from `dev`
into `main`, merged as a merge commit (not rebased, so `dev` and `main` keep one history), and the tag on `main`.
`fold` writes the fragments as `## [X.Y.Z] - YYYY-MM-DD` (today's UTC date, or `--date YYYY-MM-DD`) under an empty
`## [Unreleased]`, with "Nothing to do." as its Upgrade notes when no fragment is an `upgrade` one, sets the link
references at the foot of CHANGELOG.md, and deletes the fragments; it refuses a version that's already there.
[`.github/workflows/release.yml`](.github/workflows/release.yml) says the same at its top: the fold, the TrueNAS and
CasaOS templates' version (`deploy/check.py` fails until they name it), then the tag. On the tag, the release fails
while any fragment is left, as it would be missing from the release's notes.
- **`docker/update.json`** (#1598): the release's one-click policy, which the updater reads from the new image. Read
  the release's Upgrade notes; set `manual_steps` to `true` if any asks a release install (`compose.release.yaml`) to
  do something by hand, else `false`, and `release` to X.Y.Z. `fold` refuses until `release` names the version, and
  `deploy/check.py` fails at the tag until it does. `one_click_from` changes only when a release can't be reached in
  one click from the ones before it.
- **The image's package must be public before a release** (#1195): GHCR makes `ghcr.io/sanguity/sanguity` private
  when it is first pushed, and then no install can pull it. A repository owner changes it under the organisation's
  Packages → sanguity → Package settings → Change visibility. The release job fails until anyone can pull it. So must
  `ghcr.io/sanguity/sanguity-updater` (#1598), created private by the first release that pushes it (0.4.0): make it
  public the same way, then re-run the release job.
- **The app stores' files** (#1757), on `dev` before the fold:
  - **Pictures:** if Overview, Documents, Labs, Timeline or Costs, the logo or the demo data changed since they were
    last drawn, run `python3 tools/make_store_assets.py`, look at each one, and commit `docs/stores/`.
  - **TrueNAS's catalog:** set `TRUENAS_APPS` in `deploy/catalogs.env` to github.com/truenas/apps' newest commit (and
    `TRUENAS_VALIDATION`'s digest to its image's today), and `lib_version` and `lib_version_hash` in
    `deploy/truenas/sanguity/app.yaml` to the newest in its `library/hashes.yaml`. The `templates` job says if a default port is taken since.
  - **After the prerelease** (X.Y.Z-rc.1), run the stores' part of the deploy test with the prerelease's image:
    `gh workflow run deploy-test.yml --ref dev -f version=X.Y.Z -f image=X.Y.Z-rc.1`.
- **The Unraid templates' token** (#1759): `UNRAID_TEMPLATES_TOKEN` is a secret of the `unraid-templates` environment,
  which only `v*` tags may use, never a repository secret ([deploy/unraid/README.md](deploy/unraid/README.md)). It expires:
  check its date before the tag. A tag ruleset lets only repository admins make `v*` tags, which start the release
  that uses it: it must be in place before the secret.
- **After the release:** its last jobs run each store's files (`deploy-test`) and update
  [sanguity/unraid-templates](https://github.com/sanguity/unraid-templates). Then, by hand, once the app is in the store:
  - **CasaOS:** a pull request to IceWhaleTech/CasaOS-AppStore replacing `Apps/Sanguity/` with `casaos/Sanguity/` from
    the release's `store-files-X.Y.Z.tar.gz`.
  - **TrueNAS:** their Renovate proposes the new version by itself; if it hasn't within two days, open an issue there.
  - **Unraid:** nothing: its template runs `:latest`, and Unraid offers the update itself.
- **A prerelease** (`vX.Y.Z-rc.1`) is tagged on `main` too, after the same fold for X.Y.Z. A fix found after it goes to `dev`
  as any other; then its fragment's words are moved by hand into the `## [X.Y.Z]` section (`fold` won't write a section
  that's there, and the release fails while a fragment is left), and `dev` is merged into `main` again before the next tag.
- **The first real run of the new release steps is `v0.4.0-rc.1`** (the owner's decision): the updater image's push,
  the attestations and the digests line in the notes have only been checked by `check.yml`'s dry run and by tests
  that read `release.yml` until then. Watch that run, and make the updater's package public after it.

## How changes are reviewed

1. Unless it's one of the additions named at the top of this page, ask in the issue (open one if there is none) and
   wait for a maintainer's yes before you write it. Issues aren't assigned to outside contributors. A pull request
   nobody agreed to may be closed without review.
2. Work on a branch in your fork, push it there, and open a pull request from it against **`dev`** of
   `sanguity/sanguity`. Keep it to one change, say what it does and why, link the issue (`Closes #123`), and include
   a screenshot of the demo data for a visible change. Tick **Allow edits by maintainers**, so a small fix can be
   made on your branch rather than asked for.
3. Update the README or the docs in the same pull request when behaviour changes, and add its changelog fragment
   ([Recording a change in the changelog](#recording-a-change-in-the-changelog)).
4. CI must pass. For an outside contributor's pull request, GitHub waits for a maintainer to approve its CI run
   before it starts; it then runs in full (it needs no secrets). A maintainer reviews the code, and for a front-end change also tries it at phone width (375 px)
   and in dark mode. The browser check opens every page at 375 px; for a control that only shows after a click,
   check it there with `phone_fits` in `tests/browser_check.py`. Expect questions and requests for changes; they're normal.
5. Once approved, a maintainer squash-merges it.

By contributing you agree that your contribution is licensed under the [GNU AGPL v3.0](LICENSE) with its
[app store exception](LICENSE-EXCEPTION.md), like the rest of Sanguity.
