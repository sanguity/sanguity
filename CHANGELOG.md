# Changelog

What changed in each release of Sanguity, and what to do when upgrading to it. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/).

**Upgrading in general:** database migrations run when the app starts; there is no separate step. Read the
**Upgrade notes** of every release between yours and the new one, take a backup first
(`python -m server.manage backup`), and see [Updating](README.md#updating) in the README for the commands.

## [Unreleased]

## [0.4.2] - 2026-12-30

There was no 0.4.1: the fixes made for it are in this release.

### Added
- Sources → an import's review: where nothing in a lab, claims or payments spreadsheet settles whether dates such as
  3/11/2026 are month first or day first, it asks, with the way they were read ticked (#2032).
- README: a link to Sanguity's Instagram, [@sanguityapp](https://www.instagram.com/sanguityapp/) (#2136).
- Settings → Install → About, and `python -m server.manage version`, say whether this install is ready for 0.5.0:
  whether the start-up repairs of its records have finished, and on About how many things they left as they were, what
  this means and whether there is anything to do (#1068)
- The engine of a phone app that is being built is part of the code now. It is off, it can't be turned on for a server,
  and a server works as before (#2022)

### Changed
- GitHub's social preview picture (`docs/logo/sanguity-banner.png`): drawn again with 0.4.0's interface, and it names
  Documents among the features (#2135).
- Export everything: `settings.json` also says which units the person who made the export sees, where they chose any
  (#2022)
- Error answers: a refused sign-in, off-site copies setting, appeal or scanned lab value carries a fixed code beside
  its words, and where it is about one field, that field's name. The pages go by those instead of matching the words,
  so the right box is marked whatever the message says (#2172)

### Fixed
- Lab results dated after today (a year typed wrong) no longer stand as a test's latest in Labs' headline, Latest list,
  charts, Compare and a lab's panel, in the visit summary's order, or in the blood type under About this person. They
  stay in their lists and charts, marked as dated ahead of today, as they now are in a visit's prep too (#2033).
- Medications and Household: a dose logged from a page that doesn't show one given across midnight for the same
  scheduled time (the 12:00 AM dose given at 11:55 PM the evening before), typed or sent by the phone, is no longer
  saved a second time. The page says which dose is logged already, as it does for one logged the same day. (#2060)
- Medications: a schedule changed more than once in a day, with From set back to today or earlier, no longer asks again
  for a dose already logged, and the days before the change keep the one schedule they had. Days an earlier version
  already counted twice stay so until one of the two lines is removed. (#2137)
- A medication whose end date a portal wrote as 0001-01-01, its way of writing "none", is read as one with no end: it
  stands under Current with its schedule, unless its status says it ended. A schedule it still has gives doses and
  reminders again, so look over the medications under Current after updating. (#2138)
- Import: when loading a Sanguity export would stop the reminders or the schedule of a medication that's here already
  (it renames, merges, hides or stops it, or changes its dates), the review before saving now names each one, and says
  after or until which day where one day is right for the whole schedule (#2139).
- A record that states no allergies are known in other words, such as "NKFA (no known food allergies)", "N.K.D.A.", "No
  drug allergies" or "Allergies: none known", is read as that and no longer counted among the Overview's allergies.
  "None recorded" and "Denies allergies", which don't state it, are still listed and counted, and so is one that says
  anything more: "No known drug allergies except penicillin" was listed on the Overview but left out of its count. A
  note, comment, reaction or second code beside "No known allergies" in a FHIR, C-CDA or Epic file now keeps it listed
  and is shown after its name; adding the same file again corrects a record already here, where the file names its
  source. (#2140)
- Opening the records on a device for the first time: on a slow connection the records show sooner (6.6 s instead of 7.8
  s on a large made-up profile), as the browser now waits until they're there before it fetches the app's files for
  offline use (#2141).
- Export as FHIR: a pharmacy fill with no line of its own in the records no longer leaves the file empty, and very large
  records are exported faster (#2150).
- Import: a Sanguity export with thousands of corrections loads faster, and a value of the wrong kind in one is refused
  with the words that say which (#2150).
- Calendar feed: a medication's schedule that ends on a day the calendar doesn't have, such as 2031-02-30, runs to that
  month's last day, as Today shows it (#2152).
- Import: one that fails while it's saved leaves nothing half saved, and one that was saved keeps its file and photos
  when tidying up after it fails (#2152).
- Undo: an import's corrections are taken back even where their counts can't be read (#2152).
- Off-site copies: a backup dated ahead of the server's clock is sent once, not at every run (#2152).
- Start-up → repairs of older records: a record or file that can't be read no longer stops a repair or the start: it is
  left as it is and tried again at the next start, and the rest is repaired. Copies of one record from the same source
  are merged only where that is safe, and undoing an import that held two copies of a record puts back what was there
  before it, for events, lab results and lists (#1068)
- Sources → undo: after a connected source's copies of a record were made one, undoing an import or a sync puts back
  what was there before it, in whatever order, a duplicate lab row that was removed stays removed, and a lab report's
  count of flagged results is right. Where one import's list holds an entry from each of two servers, a sync and its
  undo change only the entry of the server it came from (#1068)
- Updating from 0.1.0: a lab record that can't be read no longer stops the start; it is left as it is and tried again at
  the next start, and the other lab records are repaired (#1068)
- Start-up → damaged data: one stored value or file that can't be read (a list of an upload's files, a record, a setting)
  no longer stops the server from starting: it is left as it is, counted, and tried again at the next start. A missing or
  different key file still stops it, and a deletion of cycle records isn't shown as done while what it still has to do
  can't be read (#1068)
- Sources → connected sources: where a lab report's duplicate copies are made one, the report kept says what the latest
  copy says (its status, the lab's comments and its flags), and undoing a sync or an import gives the earlier words back.
  A sync that changes a value while copies are still apart now changes the row shown with every result, and copies left
  that way are made one. A lab report kept from two servers' copies is the newer server's, and the day's counts of lab
  results and of flagged ones are right, after an undo too (#1068)
- Cycle tracking: "Delete all cycle data" while an import is being saved now covers that import too; its cycle records
  could be saved after the deletion was shown as done. A waiting import whose file is damaged no longer keeps the app
  from starting while a deletion isn't finished (#1068)
- Sources → Waiting for you: an upload that needs a choice from you, such as a bank file whose dates can be read
  either way, says "Needs your choice"; there and in its review, "already in the profile" is said only of records that
  really are, and only of what was read (#2205)
- Medications: a schedule line that ends today, changed when a dose of today is already logged, isn't changed, and the
  page now says so and why, and which line to edit instead, where it said "Schedule saved."; the form says so before
  you change it (#2205)
- Costs: an appeal or a dispute that can't be saved marks the box it's about and says why right under it, not only
  below Save, where a phone didn't show it (#2205)

### Upgrade notes
Nothing to do to update. Afterwards, look over the medications under Current: one whose end date a portal wrote as
0001-01-01 is no longer taken as ended, so a schedule it still has gives doses and reminders again (#2138).

## [0.4.0] - 2026-12-28

### Added
- Off-site copies (Settings → Install → Backups → Off-site copies): each backup encrypted again and sent to S3-compatible
  storage you choose (Backblaze B2, Cloudflare R2, Amazon S3, Wasabi, MinIO), kept by days, weeks and months, with
  optional object lock, a copy downloaded and test-restored monthly, and a recovery phrase that gets the key back if
  this server is lost. A new switch under Outside connections, Off-site backups, governs it (#156).
- Recovering from off-site copies on a new machine: `docker compose run --rm setup python3 -I /app/docker/setup.py
  recover-offsite` gets the encryption key back with the recovery phrase (or uses the key file), lists the copies and
  brings one back, checked, as a backup to restore. The recovery sheet now says the command and everything it asks
  for, and the first-run page points there (#156).
- Off-site copies can go to a WebDAV folder (Nextcloud, ownCloud, a NAS) instead of S3-compatible storage, with a user name
  and an app password. Each file goes up under a temporary name and is renamed once it's whole, so an upload cut short
  never replaces a good copy or the key envelope. Test connection tries that too and says how much space is free, and
  `recover-offsite` asks which kind of storage the copies are at (#156).
- Off-site copies: settings for Amazon S3, Backblaze B2, Cloudflare R2, Hetzner Storage Box, Nextcloud and Wasabi
  ([docs/off-site-storage.md](docs/off-site-storage.md)), and Test connection now passes at storage that doesn't say whether it has object
  lock, as Cloudflare R2, or where the key isn't allowed to ask. Copies are sent as locked only where the storage says its bucket has
  object lock (#156).
- Search records finds your medications by name, current ones first, and opens each on the Medications tab (#273).
- Report a problem (Settings → You): a diagnostic report to attach to an issue on GitHub, made when asked and shown
  whole before it's downloaded or copied. It holds the version, schema and kind of install, this browser's family,
  system and screen, an admin's install switches and settings that aren't secret, and counts of records by kind for
  the profiles you're on, unnamed; never names, record text, values, addresses, account names or secrets, and nothing
  is sent from the server. An admin can include the last 20 errors since the server started: where in Sanguity's
  code each happened, never its message, kept in memory only. Open an issue on GitHub fills in the version and
  browser, the bug form has a place for the file, and the footer's Report a problem and the guide's end lead there
  (#1118).
- Costs: a Firefly III transactions export can be uploaded as a payments file. Its review asks which categories, tags
  and budgets are care; only those payments are kept (deposits under them as refunds), transfers and other currencies
  are left out, and the file itself is deleted once the import is saved. The choice is remembered for the next export,
  and an export overlapping an earlier one adds only what's new. (#1164)
- Costs: an OFX or QFX file downloaded from a bank, card or HSA provider's website can be uploaded as a payments file
  (OFX 1 and 2, and Quicken's QFX). Its review asks which accounts in it are all care, which payee words count in the
  others, and whether merchants whose code says health care count; only those payments are kept, transfers, fees and
  interest are left out, and the file is deleted once the import is saved. Account numbers are never kept: an account
  is remembered by a keyed lookup and shown by its last four characters. A later download overlapping an earlier one
  adds only what's new. (#1164)
- tools/anonymise.py makes a shareable copy of an OFX or QFX statement: payees, the bank's name, account, transaction
  and check numbers and memos are replaced and its dates moved, and the copy still imports. (#1164)
- Costs: a QIF file, exported from Quicken or another money app or downloaded from a bank's or card's website, can be
  uploaded as a payments file. With categories, its review asks which are care (a parent such as Medical takes in its
  subcategories, and a split counts only its chosen parts); without them, which files or accounts are all care and
  which payee words count. When a file's dates could be read month first or day first and nothing in it settles
  which, the review asks, and those rows are never guessed. Only the chosen payments are kept, transfers are left out,
  and the file is deleted once the import is saved; the categories and words chosen are remembered for the next QIF
  file. A later export overlapping an earlier one adds only what's new. (#1164)
- tools/anonymise.py makes a shareable copy of a QIF file: payees, memos, addresses, account names and numbers are
  replaced and its dates moved and written the way they were, and the copy still imports. (#1164)
- Costs: what counts as care in each kind of payments file (a spreadsheet, a Firefly III export, an OFX or QFX
  download, a QIF file), as you last chose it, is shown on Profile → Dashboard → Costs in the words its review uses.
  Change it there (untick a category or account, add or remove payee words) or forget it, and the next file of that
  kind asks again. Sources and Costs now name every payments file Sanguity reads, the review says what it left out
  in plain words ("1 transfer"), a long number in a payments file's name keeps only its last four in the import
  history, the demo has payments from a Firefly III export, an OFX download and a QIF file, and the diagnostic
  report says, for profiles you own or edit, whether a choice is remembered for each kind of file. (#1164)
- Demo data: the demo generator (`demo/generate.py`) now also writes what a person keeps of their own, in an export's
  shapes: journal entries (side effects in the first treatment cycles, a rash with its photo, two notes, one with a
  photo, and a month of moods), an over-the-counter medication, two plan years and two bills on Costs, a family history
  entry, an insurance plan with photos of its card, two follow-ups and two records requests; and the demo profile's own
  settings in `demo-profile.json`: About this person, an emergency card, the end-of-treatment PET/CT report marked a
  key document, and a symptom group. The setup build's `settings.json` stays as it was. All fictional, and the same
  files byte for byte for the same `--end` (#1176).
- Public demo mode (`SANGUITY_DEMO=1`): the real app on fictional records only, for a public "try it" site. Visitors are signed in as a viewer with no account or cookie; every change is refused with "This is a read-only demo: nothing you change is saved."; a banner on every page says it's a demo; the records are made again every night; the app makes no outside contact, keeps nothing about visitors, and limits each address's requests. It starts only on an empty data folder, with the app serving its pages and `FORWARDED_ALLOW_IPS` naming the proxy's address, never `*`. README → Public demo mode (#1176).
- Sharing port (#1339): Settings → Install → General → Sharing port sets up a port of its own for the share links and
  calendar feeds you mark for the internet, and nothing else: the port, the address people open them at, its HTTPS (a
  tunnel's or proxy's in front, or built-in HTTPS's certificate) and its trusted proxies, each applied after a restart.
  Off until a port is set.
- Sharing port (#1339): once a sharing port is set, the server opens it at the next restart. It answers only the
  share page, the share links and calendar feeds you mark for the internet, and a robots.txt that turns search
  engines away; the sign-in page, Settings and everything else there answer "Not found." It reads and sets no
  cookie, gives each visitor 120 requests a minute (counted by the address your trusted proxies name), and demo mode
  doesn't start with one set.
- Sharing port (#1339): a share link or calendar feed answers there only if it was made for the internet (a feed can
  be switched later). Every one made before, and any made without it, answers "Not found." there, as a wrong one
  does, and still opens where Sanguity itself does. A link opened through the sharing port says so in the profile's
  activity, and a feed fetched there links back to Sanguity only at its public address, or not at all.
- Sharing port (#1339): while one is on, New share link has "Can be opened from the internet" (ticked to start with),
  and each link says whether it opens from the internet or isn't on the sharing port. A calendar feed can be made for
  the internet too, or moved there and back, each time with a new address. Settings → Install → General → Sharing
  port's Check now opens its address's robots.txt in a new tab, to see that it reaches the sharing port. The profile's
  activity says which links and feeds were made on the sharing port, and which links were opened through it.
- Sharing port (#1339): added the optional sharing port (`8444` inside the container, unpublished by default) to
  `docker/app.Dockerfile`, `docker/allinone.py`, `compose.yaml` and `compose.release.yaml` (both use
  `SHARING_PUBLISHED_PORT`, default `8732`), `.env.example`, and the TrueNAS (`38732`, off until published)
  and CasaOS templates (on Unraid it's a port to add), with checks in `deploy/check.py`, store words in `deploy/store.yaml`, and
  Cloudflare Tunnel and Caddy examples in `README.md`.
- Visit summary: Allergies and Conditions, first in What to include and ticked by default, as the records list them
  (conditions not active under their own heading, with the status each record gives; where records
  disagree, each status with its source, the condition listed as current if any says so); any condition can be left out
  of a summary, and that choice isn't saved (#1373).
- Lab spreadsheets with unfamiliar column names now open a column-matching step instead of failing: Sanguity guesses
  likely matches, files with the same column names are matched once, and your choices are remembered for future uploads
  with the same column names, whose review has a **Match again** button (#1383, #1671).
- Documents: a tab after the Timeline listing every document the records hold, by kind, year and source, found by a
  word in its title or in the text read from a scan (with the words around it); each opens in the drawer, with Open
  on the Timeline. Downloads are named by date and title, "2026-10-26 Letter from Dr. Lin.pdf" (#1399, #1227).
- Documents: **Add documents** adds several files at once, each a document of its own, or photos of a paper letter as
  one PDF of pages in order; on a phone, **Scan pages** takes the pages with the camera. Files dropped on the
  Documents tab go there too. A file that's already in the profile is refused, naming the document it matches. A
  document added this way can be deleted with its file and the text found in it. (#1400)
- Export everything carries the documents' catalogue (each document's Kind, From, tags, note, Kept at and whether it's still in the Inbox) and the profile's document tags, and loading the export puts them back; a share link carries none of it (#1401)
- Documents: each document has **Details** in its drawer: its Kind, who it's from, tags of your own, a note and where the paper is kept; Title and Date change it everywhere, as a correction does. Documents you add wait in an **Inbox** until you file them (Mark filed). Viewers read the Details; owners and editors change them. (#1401)
- The Documents page has an **Inbox** beside All documents, with each waiting document's own Mark filed; filters by **Tags** and **From**; and its search finds the words in a document's tags, From and note too (#1401)
- The Timeline filters by document **Tags** too, with the kinds and the search, and a document's row there shows its tags and "In the Inbox" while it waits to be filed (#1401)
- The Profile page has a **Document tags** card, under Dashboard and labs: owners and editors make tags, rename them, pick each one's colour from twelve, and delete one (it comes off every document holding it, with an Undo); viewers see the list (#1401)
- On the Documents page, owners and editors can choose several documents (a checkbox on each row; Shift+click or Shift+arrow keys to choose a run of them) and, from one bar, add or remove a tag, set their Kind or From, mark them filed, or download them, several at once as one zip (#1401)
- A document's drawer shows a Key document's legal kind and where it's kept in its Details too, and changing its Kind there to Key document puts it on the emergency card, as the ⋯ menu's Mark as a key document does. (#1401)
- Documents: document rules (owners and editors) tag a document and set its Kind and From by the words in its text or file name, on each document as it's added and again once its text is read; what someone set by hand is never changed by a rule (#1402)
- Export everything carries the document rules and what they set, and loading the export puts them back (#1402)
- The Profile page has a **Document rules** card, under Dashboard and labs: owners and editors make rules ("when the text or file name has these words, add tags, set Kind, set From"), change their order, turn one off, delete one, and apply one to the documents already here, said first, with an Undo; viewers see the list (#1402)
- A document's Details say what a rule set on it, and which rule (#1402)
- A document you added waits in the Inbox with a suggested date, From and title from its text; **Use these** files it with them, **Not these** puts them away (#1402)
- Documents: **Save this view…** keeps the filters, search and sort shown under a name of your own, on that profile: no one else on it sees your views, and neither a share link nor an export carries them; pin up to three to the Overview, each a card of its five newest documents (#1402)
- Documents lists 25 at a time, with Show more. The filters that are on are said over the list, each with a button that
  takes it off, and Clear filters; the number beside each choice counts only what the search and the other filters
  leave; a filter with many choices shows the most used (years: the newest), then Show all
- Explanations: `explanations.json` holds plain-language text on what a lab measures and why it is commonly done, five
  labs to start, each run through a wording lint that checks for words about a person's own result, and anyone
  signed in can read it from `GET /api/explanations`. A "?" beside such a lab on Labs, the heatmap, the Overview's key
  labs and a lab day's results opens it in the app (a bottom sheet on a phone), with the source's credit, "Not reviewed
  by a clinician yet." and the lab's page as Read more, and a lab's panel has it as "About this test"; other labs
  keep their "What is this test?" link (#1520).
- Explanations: every blood count lab with a public-domain description has one now (hematocrit, red and white cell
  counts, the red cell indices, each kind of white cell as a count and as a share, bands, segs and blasts), adapted
  from MedlinePlus and the National Cancer Institute and checked against them by a second reviewer (#1520).
- Explanations: the rest of the labs in Sanguity's own list have one now where a public-domain description exists (the
  metabolic, liver, pancreas, clotting, inflammation, cholesterol, CMV, hepatitis and urine labs, and A1c, LDH, TSH and
  vitamin D), adapted from MedlinePlus and the U.S. Centers for Disease Control and Prevention and checked against them
  by a second reviewer (#1520).
- Explanations: the labs that condition presets follow, from AFP to mycophenolic acid, have one now where a public-domain
  description exists (blood sugar, thyroid and hormone tests, heart, kidney and full-day urine tests, liver and hepatitis
  tests, iron, vitamin, hemoglobin and light chain tests, immune and HIV tests, and medicine levels), adapted from
  MedlinePlus, the National Cancer Institute and the U.S. Centers for Disease Control and Prevention and checked against
  them by a second reviewer (#1520).
- Explanations: the rest of the labs that condition presets follow, from NT-proBNP to vitamin B12, have one now where a
  public-domain description exists (thyroid, hormone and kidney tests, full-day urine tests, iron, vitamin and blood cell
  tests, autoantibodies, medicine levels and the RPR test), and so do the vital signs taken at visits (blood pressure,
  heart rate, breathing rate, temperature, oxygen saturation, BMI, height and head circumference), adapted from
  MedlinePlus and the U.S. Centers for Disease Control and Prevention and checked against them by a second reviewer
  (#1520).
- Explanations: a lab's “What is this test?” now says the unit its result is shown in, in words (“g/dL, grams per
  decilitre”), and where a result is shown in another unit than its report gave, both units. The words cover the
  units of the blood counts, the chemistry, hormone and vitamin tests and the vital signs, written for Sanguity and
  checked against MedlinePlus, the National Cancer Institute's dictionary, the CDC and the NIH by a second reviewer
  (#1520).
- Explanations: each multi-lab panel now has a plain-language description (`Blood count`, `Metabolic`, `Liver`,
  `Pancreas`, `Coagulation`, `Inflammation`, `Lipids`, `Viral load`, `Hepatitis` and `Urine`), matched across common
  report spellings too (`CBC`, `BMP`, `CMP`, `Hepatic function panel`, `Lipid panel`, `Urinalysis` and more), adapted
  from MedlinePlus. An info button beside panel headings in Latest, the Labs list, the heatmap table and the drawer
  opens the explanation in the app (or a bottom sheet on a phone), with the source credit, review status and a
  MedlinePlus link where available (#1520).
- Labs, Latest, Overview Key labs and lab result drawers: an info button ("About these results") explains the flag marks and result wording shown there (▲ High, ▼ Low, ◆ Flagged, In range, range from settings, settings range, Reported, Reported ref, from the other copy's report, and Results given in words), using the bundled explanations file (#1520).
- Claim drawer, Costs and Timeline: info buttons ("About these words" and "About record kinds") explain the billing, plan-year and record-kind terms shown there, and the denied-claim note now reads from the shared `provider-denied` explanation with an offline fallback (#1520).
- Help: **What does this word mean?** looks up a word from your records, a lab report or a bill (a lab, a group of tests,
  a unit, a word beside a result, a U.S. insurance word, a kind of record) and says what it means in general. The same
  explanations can be opened by kind. It never shows anything from your records (#1520).
- One-click updates, the server's part (#1598): Sanguity can hand an update to the optional updater, backing up and checking the backup first and holding every change until the update is done; `python -m server.manage restore --rollback` puts that backup back if the new version doesn't start, and `python -m server.manage update --end` ends an update that never finished, so changes go through again. Install activity names each step.
- One-click updates, the updater (#1598): the optional `updater` service in compose.release.yaml (off unless `.env` sets `COMPOSE_PROFILES=updater`) carries out Update now: it downloads the release's two images by the digests its notes list and checks them, waits for Sanguity's backup, then stops Sanguity, keeps copies of `.env` and the compose file, writes in the new version, starts it and checks it, and updates itself last. It has no network and is the only service given the Docker socket; setup makes its folder, `DATA_DIR/updater`.
- One-click updates go back when an update doesn't work (#1598): if Sanguity's new version doesn't start and check out, the updater puts back `.env` and the compose file, restores the backup made just before the update (when the new version had started), starts the version before and checks it. An update interrupted by a restart of the machine or of Docker is finished, or gone back from, when the updater starts again. If going back fails too, Sanguity is stopped where it can be, and `DATA_DIR/updater/WHAT-HAPPENED.txt` and the updater's log give the commands to finish by hand.
- One-click updates from the app (#1598): on a release install with the optional updater (`COMPOSE_PROFILES=updater` in `.env`), an admin presses **Update now** on the update notice (Settings → Install → General → This server). The page shows each step as it goes and comes back by itself on the new version; an admin's next page says when an update went back or got stuck, and why. While an update backs up and restarts, every page says so and changes wait. README, One-click updates (optional), says how to add the updater and what it may do.
- Labs: a test's results in a unit Sanguity can't convert to its chart's are no longer a second chart of the same name: they're charted apart and named for their unit ("Vitamin D, 25-OH (nmol/L)"), and **Sources → Waiting for you → Results in a unit Sanguity can't convert** asks what they are: **Keep them as their own chart**, **the same unit written another way** (only where Sanguity can't tell the two units apart: charted together, the values as reported, the readout saying you said so) or **another test**. Each choice has an Undo, is listed under **Your answers** to ask again, applies to later imports and goes with Export everything (#1648).
- Importing: an import's review asks about a test's results in a unit Sanguity can't convert to the profile's chart of it (keep them as their own chart, the same unit written another way, or another test), and about a test in two units within one file ("Hemoglobin (g/L)" beside "Hemoglobin"): charted together where Sanguity converts them exactly, else the same three choices. Each answer is used for later imports and forgotten with the import's Undo unless a later import used it; one left unchosen is kept as its own chart (#1648).
- Typing in lab results whose unit Sanguity can't convert to that test's chart (or two units for the same test in one save) now asks inline how to handle them and refuses to save until you choose (#1648, #1671).
- Demo and README: the fictional demo's current medications now have recent pharmacy fills and a count so
  Medications → Supply shows all three bases (Allopurinol by days' supply, Acyclovir by units and running low,
  Ondansetron as needed by a hand count), and README explains what the refill count is and isn't (#1667).
- Medications → Supply: each current medication's supply counted from its pharmacy fills, its schedule and the doses
  logged, in counts and dates ("about 5 days left · to Dec 16, 2026"; "Running low" from 7 days before it ends, or a
  medication's own number), never what to do. A medication's details say how it's counted; owners and editors set a
  usual supply and the days before, note what's left, or turn its count off; the Overview's Today's medication doses
  names those running low. The profile's days before is under Profile → Dashboard → Medications (#1667).
- Medications → Supply: Remind me puts an all-day event in the calendar feed some days before a medication's count
  ends (7, or the days set for it): "Sanguity refill", or the medication's name and the day its count ends in a feed
  set to Full. It's listed while the feed shows medication reminders (#1667).
- Settings → Notifications: Running low, a notification a few days before a medication's supply count ends, for the
  medications with Remind me on under Supply: "Sanguity: a supply is running low for Ben". Say which medication,
  off unless you tick it, puts the medication's name in yours alone (#1667).
- Prepare for an appointment: its details (a row of Up next on the Overview) hold "Prepare for this visit", your
  questions and notes for it, each shared with everyone who can see the profile or "Only me" (no one else sees those,
  an owner neither; a viewer's are always their own). Add, change, move up or down and remove them there, with Undo;
  Up next says how many questions are left to ask (#1668).
- Prepare for an appointment: "Add from since the last visit" lists the journal entries and lab results since the
  last visit in the records (or the last 90 days) and the open follow-ups; tick those to mention and they're added to
  its questions and notes, each read as the records have it now, a result with its own report's flag. On the visit
  summary's "Questions and notes for this visit" too (#1668).
- After an appointment, its visit prep: for 14 days Up next has a row for it ("After Dec 3, Dr Lee: 3 questions to tick
  off"), and once it's matched to the visit in the records (offered, set only when you say) the visit's details open
  it too. Tick each question asked or not, write the answer in your own words, make a follow-up from it, carry what
  wasn't asked to the next appointment, and mark the prep done (#1668).
- A visit prep whose appointment is no longer in the records (cancelled, moved, or its import undone) has a row in Up
  next until the appointment's day: open it to move the prep to another appointment coming up, keep it as it is, or
  remove it (#1668).
- Visit prep is in Export everything: shared preps come back when the export is loaded, and your own Only me items
  come back only for you. The demo shows a prep before a visit and one after (#1668).
- Household's server part (#1669): one request gives, for each profile an account is on and only those, today's scheduled doses with what was logged (the phone's too), the As needed medications, the next three appointments and the follow-ups whose date has passed or is within 14 days, by the account's role; each profile looked at this way shows in its activity as "opened the records on Household". The page comes next.
- Household (#1669): one page for an account that looks after two or more profiles, first in the profile menu: for
  each of them, today's scheduled doses with what was logged, the As needed medications, the next appointments and
  the follow-ups whose date has passed or is within 14 days. Owners and editors log a dose and mark a follow-up done
  there; someone who can only view a profile sees the same lines and is told why. It never says a dose should be taken.
- Household (#1669): choose which profiles it lists, from its Choose profiles… or Settings → You → Display; the demo
  profile is left off until you tick it. There too, Start on Household opens Sanguity on Household when you sign in or
  open the app, while you look after two or more profiles.
- Household (#1669) is in the README and in docs/database.md: what it shows, who can log a dose or mark a follow-up done there, and its two settings, household.left (the profiles left off) and household.start (open on it).
- What's new since the last import, its server part (#1670): for each profile, each person's own marker of what
  they've seen, and for the imports someone else brought since it, what they brought (records by kind, lab results,
  the days they cover, who brought each) and the results their own report flags, or a range from settings, said to
  be one; saying Done moves the marker on. Someone newly given access starts with nothing new. The Overview card
  comes next.
- What's new on the Overview (#1670): when someone else has brought records into a profile since you last looked, the
  Overview opens with a card saying which imports and who brought them, what they brought and the days it covers, and
  the results their own report flags, or a range from settings, each as Labs' Latest says it (in your units, with what
  was reported beside a converted value). Done hides it until something new arrives; on a phone the flagged list
  starts with the first 3. The demo profile's own import is no longer new to the admin who added it.
- What an import's results flagged, where it was brought in (#1670): once an upload, a Health Link or a connected source's
  pull is saved, its card says how many of its results are outside their reference range or flagged on their report,
  with a link to Labs; a typed-in save's line says the same. In Import history, What it brought opens a panel listing
  them for any import still there, as the server reads them, with the days it covers and the range note.
- What's new on Household (#1670): each profile's section says how many imports someone else brought since you last
  looked at What's new, and how many of their results are outside their reference range or flagged on their report,
  with a link to What's new on its Overview.
- Sources → Waiting for you: a date that can't be right but is can be answered **The date is right**. It isn't asked again, even when the records are imported again, and **Your answers** lists each answer with **Ask again**. Answers go with Export everything (#1671).
- Sources → Waiting for you: a visit, hospital stay, procedure or imaging that two imports both bring, starting the same minute with the same title, is listed under **Possibly the same**. **Merge…** opens the older one on the Timeline with **Merge with…** and the other already chosen; **Not the same** isn't asked again, even after the records are imported again (#1671).
- Waiting for you and the record drawer can now fix the date of lab results (`Fix the date…`), moving a result's day (keeping its time of day) and its row on the lab day as an undoable edit listed in All edits and kept in Export everything. (#1671)
- Demo data and docs: the fictional demo profile now includes three **Sources → Waiting for you** items — a `Total Bilirubin` result in `umol/L` beside its `mg/dL` chart, one duplicate statement payment (counted once on Costs), and one message dated ahead — and the README, database design and importer guide cover `result_day` lab date fixes, unit choices, and how lab spreadsheets with unknown column names are read (#1671, #1648, #1383).
- Household (#1671): each profile's section says how many things are waiting for you there (for its owners and editors),
  with a link to Waiting for you.
- Read lab results from a document (experimental): owners and editors can have a Quest Diagnostics or Labcorp report that's already in the records, a PDF or a scan, read again for its results table from its drawer. A scan is read by text recognition, which can misread, so every value read from a picture is shown beside its place on the page, with any likely misread marked and why, and nothing is saved until you confirm, change or leave out each one. Lines that couldn't be read as results are listed too (#1672).
- Appeals of claims: Appeal this claim… in a claim's details keeps your own record of an appeal, level by level, with
  the date the rule you picked gives for sending it, for the decision and for asking the next level (US plan rules
  under the Affordable Care Act, Original Medicare, Medicare Advantage, Medicare drug plans, or days of your own), the
  amount in question, the plan's reference and your note. Letters link to it from Documents (Kind Appeal), and an
  insurance card can say which rules its appeals count by (#1673).
- Appeals of claims on Costs: an appealed claim shows its appeal's state beside its status, the claims can be shown as
  All, Denied, Appealed or Denied and not appealed, an Appeals card lists each open appeal with the date the rule you
  picked gives, and the Summary adds up the open appeals and the amounts in question. An appeal's dates are in your
  calendar feed as "Sanguity appeal" unless you choose to show its words in your own feed, and Draft a letter makes a
  plain letter from the appeal to copy, download or print (#1673).
- Disputes of providers' bills on Costs: Dispute this bill… keeps your own record of disputing a bill with the
  provider's billing office or an independent dispute process, its status, its dates (only from the days you give)
  and its letters. A disputed bill shows its dispute's state, a Bill disputes card lists the open ones, a removed
  bill's dispute stays listed, and Export everything brings each dispute back with its bill (#1673).
- Sharing → Share links: a new link asks the name the person it's for will see at the top of its page, the profile's
  name to start with, and suggests putting the person's name where the profile's name doesn't say whose records they
  are ("My records"). Kept encrypted with the link's other choices; links made before keep the profile's name (#1678).
- Text size (Settings → You → Display): Normal, Large or Larger, your own on every device, on top of your browser's own text size; Find in Settings finds it by "bigger", "larger", "zoom", "font" or "text size" (#1688).
- Help, in your menu after Getting started: what Sanguity is, how to get an export from a patient portal or app (the
  guide's own list) and bring it in, what keeps the data safe (on your own server, encrypted, outside contact only when
  turned on, shared only with whom an owner chooses), and who to ask. The search box finds it, and its sections, by
  "help", "portal", "MyChart", "safe" or "privacy" (#1689).
- Emergency card: sections of your own (#1697). Add a section in the card's editor, with a heading you choose (up to
  40 characters, such as "Pets at home" or "Religious wishes") and lines under it; rename it, move it anywhere after
  Critical alerts, or remove it. Up to 5 per card. Each one is on the printed card at first, and on the lock-screen
  image when you tick it. In the QR code it comes after every built-in section, so it's left out first when the code
  is full, and on the wallet card and the lock-screen image it's cut short first. It's kept with the card, encrypted,
  so exports and backups carry it.
- The phone receiver is now checked on every change with the Life Dashboard Protocol's own checker (release 1.4.0):
  the uploads Life Dashboard sends from Android and iPhone are answered and kept as the protocol says, so a change on
  either side shows up before phone data stops arriving or goes in wrong (#1701).
- Releases: each release (not a prerelease) carries the app stores' files, ready to copy, as
  `store-files-X.Y.Z.tar.gz`: the TrueNAS app with its image pinned to the release's digest, the Unraid template with
  Community Applications' profile, and the CasaOS app with its icon and screenshots; `image-digest.txt` beside it
  names the image. Nothing is sent to any store (#1757).
- Documents: a document can be linked to any number of records, and a record to any number of documents. A document's drawer lists its **Linked records** (the ones it came with marked "From the import") with **Link a record**; a record's drawer (a visit's, a lab day's, a follow-up's, a records request's, a journal entry's or your own medication's) lists its **Documents** with **Attach a document**, one already here or a new one, which waits in the Inbox. Any link can be unlinked, with Undo, and a link the import made stays unlinked when the records come again; a document with no links stays on the Documents page. Export everything carries the links. (#1766)
- The demo profile now has home blood pressure and temperature readings on Body and activity, from the watch's first
  day, with the fever the hospital stay began with (#1769).
- `tools/app_test_accounts.py DATA_DIR` makes, on a development install after the demo seed, what testing roles and
  sharing needs: an admin, a member and a viewer with one-time passwords, a second profile, a share link and a phone
  secret, and prints them all. It takes the other `SANGUITY_*` paths from the data folder; run again, it says what's
  there and makes nothing twice. See CONTRIBUTING.md, Set up with the demo data.
- Sources: a **Documents** group, for owners and editors, adds documents as the Documents tab does: several files
  at once, photos of a paper letter as one PDF of pages, and on a phone **Scan pages**; then it says how many were
  added, with a link that opens them on Documents (#1862).
- Sources → Upload: when an upload brings PDFs or pictures that aren't imported (a letter sent with a lab
  spreadsheet, a photo), the import's review, or its card when nothing could be imported, offers Add as documents,
  to keep them on the Documents tab. Files dropped while Sources → Documents is shown open Add documents (#1863).
- Loading an Export everything file now says how many links between documents and records were left out because their records weren't in the file (#1899).
- Search finds allergies, problems and relatives in the family history by name, on every page, and opens each where
  it's listed. An allergy recorded as resolved, inactive or refuted, which the Overview leaves out, is said to be on
  file, with its status. "Vaccine" finds immunizations, and "log out" finds Log out.
- Password: a count toward the shortest password allowed as a new one is typed.
- Import: the review says whose records a file holds, by the name and birth date in it, and says so when they aren't
  this profile's or there is more than one person or name. It stops nothing, and isn't kept after the review.
- Import: the review names records already here that a file marks as entered in error, cancelled or withdrawn. It
  leaves them as they are.
- Type records in: a payment may be a refund.
- Documents: Undo after Mark filed and after a change to several documents at once (Kind, From, tags): each goes back
  to what it was, in the Inbox if it waited there. One changed since is left as it is, and the message says so. Select
  all shown chooses every document in the list at once.
- The search box finds a document by its note, its From and its tags.
- Household is in the sidebar's Manage and under More on a phone, for an account on two or more profiles.
- Help answers "How do I share this with my doctor?" and "How do I add someone in my family?".
- Waiting for you asks about a payment that may have paid part of a claim ($100 to the provider of a $250 share): "Yes, part of it" links it, so only what's left stays not yet paid; "Not this claim" is kept, isn't asked again, and can be taken back under Your answers; "It paid no claim" settles it for every claim at once. Costs counts both until you say.
- Upload files: the review of a Sanguity export says which of its corrections change records you have, before you
  save: "hides “Office visit”, Mar 4, 2025", changes to medications first, then unit choices, the first five by name
  and how many more (#589).

### Changed
- The anonymiser has a rule for every field an export can hold, visit prep, follow-ups, document details, tags and rules included.
  One it doesn't know loses its words and is named in the report (#34).
- A file attached on Costs or in Type records in (a bill, a payment's receipt, a letter) is now checked as one added on
  the Documents page is, and a photo is saved without its location, camera and time. GIFs, password-protected PDFs and
  damaged files are no longer taken there. Files saved before stay as they are (#1128).
- Costs: a payments spreadsheet (CSV) is still read whole, every row a payment, and its review now has Change: untick
  Every row is care to keep only the rows in the categories you tick (from the file's own category column, as an
  Actual Budget export has) or with the payee words you keep. Only those payments are saved, and the file is deleted
  once the import is saved; until then it's kept encrypted, left out of Export everything, and discarded after 7 days
  waiting. The categories and words you chose are offered again next time; every row is still read first. A row of
  zero, such as an Actual Budget split's own row, is no longer saved as a payment. (#1164)
- The demo profile now fills every page: a journal with photos, an own medication, plan years and bills, an insurance
  card, follow-ups, records requests, the person's details, an emergency card and a key document (#1176).
- Pages show sooner on a slow connection. Sign-in and setup load a small stylesheet of their own instead of the
  whole app's, and only the part of the shared script they use; every page now shows without waiting for its scripts
  to arrive. At 1.6 Mbps, sign-in shows in 448 ms instead of 1,436 ms and the Overview in 1,248 ms instead of
  2,756 ms (#1321).
- The records page is ready sooner on a slow connection. Labs, Body and activity and Costs load their part of the
  app when first opened, and in the background once the page is ready: at 1.6 Mbps the Overview is ready in 6,019 ms
  instead of 6,805 ms (#1321).
- Pages show sooner on a slow connection: each loads only the styles it uses. At 1.6 Mbps the Overview shows in
  1,124 ms instead of 1,248 ms and Settings in 940 ms instead of 1,188 ms (#1321).
- Pages load sooner on a slow connection from the published image: its scripts and stylesheets are sent without
  their comments, about 40% less. At 1.6 Mbps the Overview is ready in 4,848 ms instead of 6,345 ms, and shows in
  708 ms instead of 1,136 ms (#1321).
- The records page asks for your records while its scripts are still arriving, not after: at 1.6 Mbps the Overview
  is ready in 4,204 ms instead of 4,848 ms (#1321).
- Pages open sooner on a slow connection: stylesheets and scripts are compressed harder, and the Overview no longer waits
  for what's new and your workout visits after its scripts. At 1.6 Mbps it is ready in 3.8 s instead of 4.2 s (#1321).
- Pages open sooner on a slow connection from the published image: each page's scripts come as four or five files
  instead of up to 53, and the browser keeps them until an update changes them. At 1.6 Mbps the Overview is ready in
  3.3 s instead of 4.0 s, and Settings, Sources and Sharing load 8 to 16% sooner (#1321).
- Emergency card: the conditions it suggests now include those any record calls current: active, a recurrence or relapse, or
  given no status by any (#1373).
- Share links: a link's page now opens each section with one short line, such as "Each test's latest result. A test's
  name opens its history.", instead of the long list of what the section shows. The New share link form keeps the long
  list, so the owner still sees everything a section shows (#1375).
- Sources → Upload files: when a lab, claims or payments spreadsheet has dates that could be read either way, the review
  says so in the open before you add it, instead of among its collapsed notes (#1383)
- Add → **Document** opens Add documents on the Documents tab; Sources → Type records in no longer has "Letter or document" (#1400)
- Key documents are part of each document's catalogue: a mark made before moves there once when the app starts, and the emergency card says the same as before (#1401)
- Export everything names each document's file by its date and title, as a download does ("2026-10-26 Letter from Dr. Lin.pdf"); exports made before still load (#1401)
- A document's file name, downloaded or exported, is never too long for a computer to save, nor a name Windows keeps for itself such as "CON" (#1401)
- Docs: `CONTRIBUTING.md` adds "Adding an explanation" (allowed public-domain and non-copied sources, plain-language
  rules, the wording lint and `allow`, the second-reviewer check, and `reviewed`), `README.md` describes the built-in
  explanations and notes they explain terms in general without contacting outside services, and
  `docs/security-review.md` completes the `GET /api/explanations` row (#1520).
- Medications: a pharmacy claim the insurer denied or replaced is kept in a medication's history, said as "Claim denied"
  or "Claim replaced", but is no longer taken as its last fill, counted among its fills or drawn with a days' supply
  (#1667).
- Costs: pharmacy claims are counted as claims ("12 pharmacy claims", "Prescriptions (12 claims)", a "Claims" column), since a denied one is among them. Medications: hovering a denied or replaced pharmacy claim's mark on a medication's lane says "Claim denied" or "Claim replaced".
- The visit summary's "My questions" is now "Questions and notes for this visit": the chosen appointment's questions and
  notes (or those not for a particular appointment), the same ones as in its details on the Overview, added, changed
  and removed right there. The PDF prints each question with a box to tick and a line for the answer, then notes and
  what to mention; your "Only me" items print only on your summary. Your questions draft moved into your own list,
  not for a particular appointment, still only yours (#1668).
- Notifications of new records (#1670): New records (was New results) is offered on every profile, whether or not
  connected sources are on, and is sent when someone else's import brings records into the profile: an upload, records
  typed in, a document added, a Health Link, a connected source's pull or the command line's import. Never to the
  person who brought it, and at most one for a profile every 10 minutes. It still says only "Sanguity: new records
  for Ben".
- Today's doses, on the Overview, Medications → Today and Household: the buttons say what they do (Mark taken, Mark
  taken late, Mark skipped), and a dose once logged reads as done, not as a button: "✓ Taken · 4:15 AM".

The period bar's buttons say "5 years", "2 years" … "30 days" in whole words, the short "5y" only where the bar is too narrow (their spoken names whole either way), and Medications' Over time follows the period bar instead of a second period control of its own (#1682).

- Medications → Add a medication: How often, the schedule's own times, amounts and days, is in the form, optional;
  filled in, the medication is added with its schedule line. Stopped, Stopped today and Why it stopped are behind
  "It has stopped", for a medicine taken in the past; editing one shows them as before. Route is lower down (#1683).
- Medications → Add a schedule: its times are said in your time zone by its place, "New York time" for America/New_York;
  with none set, it says they're in UTC as no time zone is set, and links to Settings → Display to set yours (#1684).
- Sharing → Activity: each entry says what happened, a medication's too ("removed a dose log", "paused a medication
  reminder", never which medication), and the kinds of activity come in five groups (Records, Imports and downloads,
  Medications, Settings and the profile, Sharing and connections), each chosen whole or by one of its kinds (#1687).
- Install templates: the TrueNAS app, the Unraid template and the CasaOS app take their name, description, links,
  screenshots and the words for each folder, port and variable from one file, `deploy/store.yaml`, so every store says
  the same; CI fails when one of them differs from it (`python3 deploy/stores.py --check`). The CasaOS app now
  describes each service's variables, ports and folders (#1757).
- Install templates: the app stores show Sanguity's icon on a transparent background (an SVG for CasaOS), a CasaOS
  thumbnail, and five screenshots of the fictional demo, Documents among them, each at the size the stores ask for,
  from `docs/stores/`; `python3 tools/make_store_assets.py` draws them again (#1757).
- Releases: after each release, every app store's files are run as that store runs them, with the published image: TrueNAS's
  own test script, the command Unraid makes of the template, and the CasaOS AppStore's build, each then set up and signed
  in to (#1757).
- Install templates: the TrueNAS app follows the TrueNAS Apps catalog's current rules. Its default ports are 38730
  (web), 38731 (phone uploads) and 38443 (built-in HTTPS, off until published); its category is Health; it uses app
  library 2.3.24. Setup runs as a one-time helper with no network, and the other three containers share a network of
  their own. The install form gains a Labels setting and loses the two legacy fields, Public Origins and Secure
  Cookie. The first steps are in the app's notes. CI runs TrueNAS's own metadata and port checks on it (#1758).
- Install templates: the Unraid template has a repository of its own, sanguity/unraid-templates, which each release keeps
  up to date and Unraid reads the template's changes from (#1759).
- Labs: when every lab has a single result, a lab charted on Labs now shows as its table rather than a chart of one point;
  a lab you pick Chart or Table for keeps that pick, after a reload too (#1764).
- Contributing: each pull request records its change as a file of its own in `changelog.d/` (`<issue>.<section>.md`)
  instead of a line under `[Unreleased]` in CHANGELOG.md, so pull requests no longer conflict over the changelog;
  a release folds them in with `python3 .github/scripts/changelog.py fold X.Y.Z`, which also sets the link
  references, and the release workflow fails on a tag while any fragment is left (#1774).
- Sources: Waiting for you is a group of its own, and lists results and payments that may be the same and dates that
  can't be right (after today, before the birth date, before 1900), each settled there; Add's count counts them too.
- Start from a condition (Profile → Dashboard): the conditions the problem list names are a group of their own at the
  top of the picker, "From the problem list", ticked to start with, each showing the problem it came from, in place of
  a sentence and a button for each. The matching is closer: a problem's ICD-10 or SNOMED CT code is read before its
  words (FHIR imports now keep a condition's code, as C-CDA's did); only the most specific condition is offered
  ("chronic lymphocytic leukemia" no longer also offers "Cancer, during treatment"); "thrombocytopenia" alone no longer
  offers immune thrombocytopenia; and a problem in remission, a history of one, resolved or status post is offered only
  a preset that's for after it, never "during treatment", and a family history nothing (#1831).
- Sources → Upload: PDFs and pictures that come with an upload but that no importer reads (a letter sent with a lab
  spreadsheet, a photo) are no longer kept with the import's files. They're kept apart, to be added as documents:
  removed when the import is cancelled, or once it's saved or fails, at the app's next start a day or more on, unless
  they're added (#1863).
- Licence: an [exception](LICENSE-EXCEPTION.md) to the AGPL-3.0 lets Sanguity's code be published in app stores, with its
  full source still free to everyone; contributions are made under both (#2017)
- Built-in HTTPS's and the sharing port's lines go in `compose.override.yaml`, which an upgrade leaves alone, and no
  longer in `compose.yaml`, which it replaces. One-click updates keep working with them there.
- Export as FHIR: the page and the zip's README.txt name everything that stays out (logged doses, dose schedules,
  visit questions, follow-ups, bills, insurance cards and more), and README.txt says how many of each.
- Help and the README say what an admin can do: one could give themselves access to a profile. They also say that an
  admin may send encrypted backup copies to storage they choose.
- README: running a command and restoring a backup on CasaOS and TrueNAS, and what you need before installing (Docker
  Compose 2.24 or later).
- The released image carries Sanguity's licence and Tesseract's, in `/app/licenses`.
- Search finds blood pressure, heart rate, oxygen and the other measurements on Body and activity, where they're
  charted, not only where one is typed in.
- Settings, Install: until an admin has two-factor sign-in, each page says so once, with a button that goes to set it
  up, not on every card.
- Creating the first other account says beforehand that the admin will then need two-factor sign-in to manage the
  server.
- New share link: a link that would open only on the home network says so before it's made, and offers the visit
  summary to print or download instead.
- Settings, General: a server name typed and not saved counts as a change: leaving the page asks first, and Save and
  Discard take it in.
- The getting-started guide's last step is shorter: how a medication's supply is counted opens when it's wanted.
- Documents: search finds words in any order, some in a document's title, tags, From or notes and some in its text.
- Document rules and the Documents search match words with or without their accents ("resume" finds "résumé").
- Overview: the newest readings taken at home are said when they're newer than the latest draw, and today's doses come
  first on tablets and small windows too.
- Overview, Labs and share links say how many results came with no reference range, and when a result given as a bound
  may be in or out of its range. Key labs and Labs' Latest head the range column "Place in its range".
- A lab day's drawer offers "Fix a result's date…" once, not beside every result.
- Costs, Payments and bills: the headline says what you paid and what isn't yet paid apart, and what bills ask beyond
  their claims' shares is said beside it. Denied includes claims the insurer rejected or didn't cover.
- Waiting for you asks about a claim that came both in an insurer's own file and in a spreadsheet, so it can be merged
  and counted once.
- Urine, spinal fluid and other results that aren't blood have charts of their own ("Glucose (urine)") when a file has
  no codes but its specimen, or a panel of nothing else, says so. Urine results added before stay on the chart they
  are on; new ones start the new chart.
- A PDF holding two lab reports can be added, each result with its own specimen number, doctor and date, and one
  marked Preliminary, Partial, Corrected or Amended says so on its results.
- Urinalysis counts such as "10-20 /HPF" are read from Quest and Labcorp PDFs.
- A scanned lab report added under Upload files says how to have it read: add it as a document, then Read lab results
  from this….
- Deleting a profile now asks you to confirm it's you (password, a code or a passkey), after its name is typed.
- `server.manage import` asks before it replaces a profile's records or its own settings (`--yes` in a script).
- The README is shorter: signing in with OIDC, connecting a phone and off-site copies each have a page in `docs/`,
  linked from their old places.
- Timeline: "Chart activity" is now "Calls and chart notes". The Overview and Search say "Conditions", as the visit
  summary does. Settings and document tags use American spelling throughout.
- Settings, Sources and messages write a place one way, with arrows and its part: Settings → You → Display. Password
  lengths, the fresh check, the cookie and wrong tries are under Advanced in the sign-in rules; searching for one
  opens it.
- Documents says its name once at the top. The Overview's periods run in the same order as the other pages'.
- Disabling another admin's account asks you to confirm it's you, as making or removing an admin does.
- A document's Details: a field someone else changed meanwhile is shown before yours is saved over it.
- The sign-in page gives the whole command that resets a forgotten password, to run in Sanguity's folder, with a link to how other kinds of install run it.
- The recovery sheet says where to get Sanguity, and not to create an account before recovering.
- Share link: medications and lab results come before visits, and the claims are folded until you open them; a print has them all.
- New share link: the name they'll see starts as "Patient". The profile's own name is shown when you type it in or leave the field empty. Links already made stay as they are.
- Sources: "Documents" is now "Add documents".
- Lab spreadsheets: the review names, in one line shown open, the columns that weren't read.
- Costs, a claim's details, Type records in and share links say "Paid by insurance" for what insurance paid.
- The README is shorter: the server's settings and public demo mode each have a page in `docs/`, linked from their old places.
- Key labs say a change as every other page does: "↑ 0.8", "↓ 0.4" or "no change", no longer "+0.8" or "±0".
- A share link's lab results head the range column "Place in its range", as Labs and the Overview do.
- PDF of this day's results lists its spans in the order of the other pages' periods: Everything, 5 years, 2 years, 1 year, 6 months.

### Fixed
- Medications: a dose's amount is kept and shown as you typed it. An amount with more than four decimals was rounded
  (0.00025 mg became 0.0003), so check the schedules and logged doses that have one. A schedule where one time has an
  amount and another has none now says so. An export with an amount that had been rounded to 0 loads again (#2115).
- Loading an export with many logged doses is faster.
- Many copies of one result no longer slow an import's review and the page (#96).
- Off-site copies: **Bring back** and `recover-offsite` now work where the backups or key folder can't hold hard links
  (exFAT, some network shares) (#156).
- Off-site copies: a new recovery phrase that couldn't be finished (the storage out of reach, or the app stopped) no
  longer holds off deleting old copies for a week as if another Sanguity used the folder (#156).
- Off-site copies: where two Sanguity installs use one folder, one no longer takes the other's key envelope for an old
  one of its own under the same name (#156).
- Sources → Upload files: a review left open while another upload was added now asks what a result in another unit is,
  as a new upload of the same file would, instead of saying it goes with the test of the same name and then charting it
  apart (#497)
- Settings → Set up a source: on a slow server, the page no longer jumps back to the top of the section after you've
  started using it, which could hide a source's Test result (#502).
- A scroll made just as a chart's drag, zoom or finger's pan is let go is no longer cut short: as the charts were drawn
  anew the page was shorter for a moment, and a scroll toward its foot then stopped there, 300 px of 600 lost (#985).
- Payments settings: an OFX or QFX choice using only health care merchant codes is now kept and shown in the summary line instead of reading “nothing chosen”, and opening Change without changing anything keeps the saved choice as it was (#1164).
- A button clicked just before the visit summary's or the emergency card's preview was drawn again (or a document
  search was asked) no longer ignores the next click until that preview's answer is in: a preview or a search changes
  nothing, so it holds no button (#1206). On a profile's page just opened, Reset to defaults asked, cancelled and
  clicked again could do nothing.
- Results given in words ("Detected", "No growth") count as results: the visit summary no longer says "No results since" your last visit when one came in, and one its own report flags is listed, in its words with its flag, in the summary's out-of-range list, visit prep, What's new, the Overview, Labs' Latest and a share link. Those pages could say nothing was outside its range while leaving it out. A trend's Now is the newest result, in words too. One the report doesn't flag is never judged, and where its own report can't be told, the page names the tests and says they aren't judged (#1236).
- A result given in words whose report gives another expected value and no flag ("Detected" where it expects "Not detected", "Positive" for "Negative") is no longer left out in silence: the visit summary names every such test with its words, and the Overview, Labs and a share link name them first, saying they aren't judged (#1236).
- Overview: Key labs now says how many other labs are outside their reference range at their latest results, with a
  link to Labs. They were left out without a word when they weren't a key lab or from a recent draw (#1268).
- Log out works as soon as your menu shows it: pressed while a page was still loading, it did nothing (#1321).
- Off-site copies: the note beneath each choice in the set-up dialog keeps its indent under its option (#1321, #156).
- The records page asks again when a request started as the page opened fails or returns a server error, so a brief
  blip no longer leaves the page saying it is offline or showing a 502 once the server is back (#1321).
- Sharing port (#1339): Sharing's words are true however your server is set up. A share link or calendar feed left off
  the sharing port is said to be so, not "home network only", as a public address opens it from outside too; a sharing
  address on your own network isn't called the internet, and a link made there has the note that it opens only there;
  links that have ended no longer say where they open. The note beside a link at a local address, and the README, point
  to the sharing port as a way to share outside your home, without the rest of Sanguity. A marked feed given a new
  address while no sharing port is on comes off the sharing port. The port's help says to use 8444 in a container.
- Importing C-CDA records: when documents in one upload give a condition two statuses, both are kept. Only the first file's was (#1373).

Costs' Summary has one time control, its own Year: the period bar, which only Claims and Payments and bills follow, is hidden there and comes back on those views with the period you picked (#1381).

- A lab spreadsheet that can't be read, as one with two of the three columns it needs, is no longer met by a list of
  every format Sanguity reads. The refusal says which columns it lacks and which it has, and that a lab spreadsheet
  needs the date, the test name and the result value; it offers a template to download (lab-results.csv) and Type
  records in, where rows copied from a spreadsheet can be pasted, and the issue form is under "Still stuck?" (#1383).
- Lab spreadsheets: every row of a file is now either read as a result or said on its review. A review names the column
  names repeated further down, rows caught inside a quote mark that was never closed, and rows above the column names.
  Excel's own first line, "sep=;", sets how the columns are split, a column name may run over two lines, and a file with
  results but no row of column names is refused in those words (#1383).
- Lab spreadsheets: when a file names its columns again further down in another order, reading stops there and the review
  says from which line, instead of reading results from the wrong columns (#1383).
- Lab spreadsheets: a value with a decimal comma and no quote marks around it in a comma-separated file ("4,1") is no
  longer saved as 4 with 1 as its unit. The row is left out and the review names it; where the digits may be a column of
  their own, the whole number is kept and the review asks you to check it (#1383).
- Documents (#1398):
  - Delete takes every copy: the one made when lab results were read from the document, its corrected title and date, and
    other documents' links to it. While a read of its results waits, Delete says so.
  - Results read from a document keep it after an export is loaded, or an undone import is loaded again.
  - Saving Details no longer drops a tag that a rule or another editor added since the page was opened.
  - A Kind, From or tag chosen in the bulk bar is the person's own, also when a rule had set the same: the rule's Undo and
    Apply leave it. A letter attached to an appeal keeps its Kind in the Inbox.
  - Upgrading from 0.3.7, a file marked as two kinds of key document keeps the second mark as a line in its note.
  - A change is refused, with nothing written, when the person's access ended while it was being prepared.
- Documents (#1398): a list that couldn't be loaded is asked for again when the tab is opened again, or a record or
  document that needs it is, not only after the page is reloaded.
- Add documents opened by its button no longer shows the choice of how to add them before there are two files:
  picking "One document of these pages" there hid it, so it couldn't be changed back; Add is off until a file is
  chosen (#1400).
- Documents, tags and rules: when the sign-in has ended, Add documents and the other actions say so, with a link to sign in again in a new tab, and keep the chosen files and what you typed, instead of "Not signed in." or leaving the page (#1400)
- A Document rule's form says what **Any of these words** does when you type more than one (a match on any one of them), and **Apply to existing documents…** lists the first ten documents it would change before you confirm (#1401)
- The Documents page says **Reading its text…** while a document just added is still being read, and then shows what the Document rules set and what is suggested, without reloading the page (#1401)
- A suggested title for a document is no longer the person's own name, alone or after a label such as "Patient:" or "Dear": the next line that reads as a title is suggested (#1401)
- The Documents page links to **Document rules**, for those who can edit them (#1401)
- Documents: a document's panel shows the Kind, From and tags its list shows, once a Document rule has set them after the
  page was loaded, instead of what they were until a reload (#1402)
- Explanations: a lab result in `G/L` no longer says "grams per litre" in its explanation, since `G/L` can mean cells
  (giga per litre) rather than grams (#1520).
- Explanations: a `Renal function panel` is no longer matched to the metabolic panel's description, which covers liver
  tests not in that panel (#1520).
- Records → a lab result's drawer: after Not the same, focus now moves once, to the section's heading or the drawer's
  title, after the details are drawn; a screen reader used to hear the title, then Close, then the title again (#1541).
- One-click updates: when Sanguity restarts before the update page polls the applying state (its last answer still backing up), the page now shows "Waiting for Sanguity to start again…" and removes the Cancel button and error line instead of showing "You're offline" (#1598).
- The visit summary, the Overview and share links made before this version: a lab you picked brings its results in every unit. Once a newer result came in a unit Sanguity can't convert ("Vitamin D, 25-OH (nmol/L)"), a link, a trend or a key lab's tile could show the older unit's as the latest, and the Overview could say "Nothing outside its reference range" or "not repeated since" when there was a newer one. Each unit is still shown apart, as reported. A new share link shows exactly the labs you tick, each unit ticked on its own, and your list of links says when a test on one has results it doesn't show, and in which unit (#1648).
- Notifications: a running-low notification is no longer lost when the notification server is down on the morning it's
  due: it's tried again each day until the supply's count ends. Nor is it lost when Running low is turned off and on
  again, or the server's address cleared and set again, before it's sent. One that was sent is never sent twice (#1667).
- Getting started guide: the last step now explains Supply on the Medications tab, Remind me in my calendar, Running
  low notifications (with Say which medication off by default), and where to set Days before a supply ends to say it's
  running low (#1667).
- Household (#1669): a dose that someone else logged that day after your page was shown isn't logged a second time from
  the old page. It says there, at the dose you tapped, that nothing was logged and who logged what; if it's another dose, press
  again. A medication's Log a dose, and Today's doses on Overview and Medications, do the same. A dose that fits none of today's scheduled times is now listed with its
  medication. Two doses tapped quickly are both saved. Household, and Today's doses on Overview and Medications, are read
  again when you come back to the page.
- What's new and notifications (#1670): an import that brought only menstrual cycle records no longer tells someone who
  can only view the profile that something arrived. One medication whose name can't be looked up no longer holds back
  everyone's notifications after it: it goes without the name.
- Household (#1670): opens about twice as fast after the records of a profile with something new changed, and still
  shows a profile's doses when what's new there can't be counted.
- A result dated ahead of today (a year typed wrong) is no longer the visit summary's "Now" for its test, or the latest on a share link. The summary names the tests that have one, never reads as clean because the only result since the visit is one of them, and the link marks it "dated ahead of today" and leaves it out of the history's chart (#1671).
- Importing: a test named with a word in brackets ("Testosterone (Free)", "Creatinine (Urine)") is never offered as the
  test without it: only a bracket that is the results' own unit ("Hemoglobin (g/L)") makes a test's results in a second
  unit. An Epic MyChart export's "Creatinine (Urine)" or "Calcium (Ionized)" no longer has "Creatinine" or "Calcium"
  filled in as its series. A match made before is still used: change it under **Profile → Labs and ranges → Lab name
  matches**, with the results already saved if you choose (#1671).
- Importing: **They're the same unit, written another way** holds when the import brings the test's first results too: the
  two were left on charts of their own and asked about again in Waiting for you when most of the file was in the unit
  asked about (#1671).
- Importing: a test whose name comes in two letter cases ("Quixotin" in ng/mL, "QUIXOTIN" in mg/L), in one file or
  beside the profile's chart, is asked about in the import's review as one test in two units, no longer left on two
  charts without a word (#1671).
- Typing lab results in: a test kept as its own chart in its second unit isn't asked about again at the next save (#1671).
- Typing lab results in: a test typed in two units Sanguity can't convert between is asked about in that save too, no longer
  left on two charts without a word (#1671).
- Importing and typing lab results in: a test in two units Sanguity converts exactly has **Chart them together** picked
  only where nothing says they may be two tests. Where they come from different panels ("Protein" in Chemistry and in
  Urinalysis), have different codes from their source or are named in two letter cases, the question says so, nothing is
  picked, and the import or save waits for your choice (#1671).
- Importing and typing lab results in: results in the chart's own unit are no longer left on a second chart when most of
  the file is in another unit; they're asked about with the rest (#1671).
- Importing: results of a test the profile charts, in another unit Sanguity converts exactly, are asked about in the
  import's review when they come from another panel or have another code of their source (urine "Protein" beside serum
  "Protein"), instead of joining its chart without a word. Kept as their own chart, they're named for their unit. Where
  either names no panel they join it as before (#1671).
- A lab result dated ahead of today (a year typed wrong) no longer moves the end of "Last 2 years" and the other periods
  there, which hid your real results from Labs, the Timeline and Body and activity. It's still under All, and a shared
  link no longer gives its date as the latest draw (#1671).
- Shared links: a result dated today in the sharer's time zone counts in the headline for someone a day behind (#1671)
- Visit summary, visit prep and share links: appointments, visits and results are on the day they were where you are (your time zone in Settings), as on the rest of the page. A morning visit in Sydney couldn't be prepared for on its own day, and a late-afternoon one in the US was printed as the next day's. A share link uses the time zone of the person who made it, and a time on it says its offset ("UTC−8"), not the time zone's name, which could tell the city you're in (#1671).
- Uploading an Export everything zip now shows, without opening the notes, what only the command in its README.txt brings back; Export everything says it too (#1671).
- An upload of several zips, folders or files now names the ones that weren't read, each by its own name, at the review, when there's nothing new, when the import fails and in Import history, so you can add each by itself (#1671).
- Your profile menu, with no other profile shared with you, says where someone else's records come from: "Looking for
  someone else's records? Their owner can share them with you; your username is …" (#1677). It offered only New
  profile, which led to a second copy of a family member's profile.
- A share link made while Sanguity is open at a local address (like 127.0.0.1, a home-network address or a name like
  nas.local) now says beside it that it opens only on this computer or its network, so someone outside, like a
  doctor's office, can't open it, and where the public address is set: a link to Settings → Install → General → Host
  for an admin; anyone else is told an admin sets it. A calendar feed's address made there points to the same place.
  A link made from a public address shows no such note (#1679).
- An upload left at its review (the page loaded again before Add) is no longer easy to think lost: Sources → Upload
  files lists each one waiting, with Review to open its review there, and an empty profile's Overview says an upload is
  waiting for your review, with a link to it, instead of "Nothing is imported yet" (#1680).
- Overview → Labs: a Key labs row and the featured trend's "Open … on Labs" now open Labs at the Overview's period (6
  months, 1 year, 2 years, All or Since diagnosis, say), the one period the README promises on every tab; both
  opened at 6 months whatever the Overview showed (#1681).
- The sign-in page says what to do about a forgotten password: ask whoever set up Sanguity to reset it, and for that
  person, `server.manage reset-password` with their username on the server (#1685). It said nothing.
- Sources → Phone and watch, when phone setup isn't finished on the server, tells someone who isn't an admin who can
  fix it ("Whoever set up Sanguity needs to finish phone setup…"), with no talk of folders or the README; an admin
  still reads what's missing and where it's explained. And the records page's sidebar, its foot and Health say the
  phone's last readings came at the same time Phone and watch does, not an older date kept inside the readings (#1686).
- Phone receiver: an upload without a sequence, or with one that isn't a whole number from 0 to 2^53 - 1, now updates
  the day's steps, distance and calories it carries, as the Life Dashboard Protocol says; it was read as sequence 0 and
  lost to any day kept before it, and a sequence past 2^53 - 1 kept every later upload's day out (#1701).
- Phone receiver: a signed upload that isn't JSON as the Life Dashboard Protocol reads it (NaN or Infinity, a number too
  large to hold, half of a surrogate pair, nesting past 64 levels, the same name twice in one object, or not an object)
  is now answered 400 and nothing of it is kept; parts of it were kept before. A Health Auto Export upload that isn't
  a JSON object is now answered 400 and not kept too; it was kept, and failed each time it was read (#1701).
- Phone receiver: a signed upload of another major version of the Life Dashboard Protocol (`"protocol": "2.0"`) is now
  answered 400 and not kept, so the phone shows the failure; it was kept as if it were 1.x (#1701).
- Phone receiver: a Life Dashboard upload from another sender, with a `source` of its own, is now folded in as the
  Android app's is; it was archived and left out (a Screen Time upload still is). Its heart rate variability is read by the method it says (RMSSD or
  SDNN), and without one it is kept but drawn on neither line; an iPhone's stays SDNN and Health Connect's RMSSD (#1701).
- A backup from before schema version 10 restored onto this version: a lab result at the limit of a one-sided range
  (5 against "<5") is read High once the app has started, as one imported since is. The start gave such results their
  range's edge before it loaded that backup's records into the database, so those were left without one (#1736).
- Labs, Latest: each row's words for a screen reader now say its trend over the 6 months up to its result, as its
  small chart draws it, with that span's count of results, not "trend in the period" whatever period is chosen
  (#1737). The Overview's Key labs and share links, whose small charts do cover the period, still say the period.
- In Labs' list of lab values, a panel's heading is named for the panel alone: its "<panel>, all" checkbox (#1696) now
  sits beside the heading rather than in it, so a screen reader moving by headings no longer hears the panel's name
  twice ("Comprehensive metabolic panel, all Comprehensive metabolic panel", #1738). The box looks and works as before,
  and clicking the panel's name still ticks it.
- The one-time "Updated to Sanguity …" notice an admin sees after an update is now at the top of the page's main
  content, so moving by landmark meets it and Skip to content no longer jumps past it, and a screen reader now says it
  as it appears (#1739).
- Your menu's version is heard with a screen reader: moving with the arrow keys past Log out to Copy details for a bug
  report reads the version shown above it ("Sanguity 0.4.0-dev …") as that item's description. Before, the arrows
  passed the version by and nothing read it (#1740).
- `python -m server.manage config reset --all` on a settings file that can't be read said "Nothing to reset" although it
  had replaced the file with the defaults. It now says the file couldn't be read and was replaced with the defaults
  (#1741).
- A medication of your own that started long before the records (say in 1850) no longer squeezes the overview strip on
  Labs and the Timeline, or All's dates, into a sliver: they start at the earliest lab or record, as before it was
  added. A start or stop date after 2200 is refused when a medication is saved; a date before 1900 is still asked about
  and kept (#1742).

A medication name of 200 letters with no space wraps on the Medications page, in its rows, Today and the drawer's heading, instead of widening the page to about 2,300 px and covering Add a medication on a phone (#1743).

- A success after a failed action (a wrong check code then the right one before Remove on Accounts, a refused then a saved plan year on Costs) is no longer read out together with the old error (#1744).
- On a profile's page, opening People or Share links no longer has a screen reader read out the reference ranges' sentence ("Every lab result here has a range or flag from its report, so none of these would be used yet.") about a section that isn't open: it is plain text in its own section now (#1745).
- The same lab result from two sources with its time written a few minutes apart (8:00 in one file, 8:05 in the
  other: the same lab, value and unit, on one day) is now offered under "possibly the same" in the upload preview and
  the records, where before it imported as new and the Timeline counted it twice (#1746). Times up to 15 minutes apart
  on the same day are offered; nothing is merged until the person answers "Same result".
- Settings: a one-value setting saved as it's picked (the theme, the time zone, the date format, a choice such as
  what Latest shows, a profile's tax-year month), picked twice and the page left at once, now keeps the later pick
  on a slow network, as Units does since #1730: Dark, then Light, then leaving at once could end on Dark (#1749). A
  change made to one of them in another tab meanwhile is now said and shown, not saved over.
- Getting started: the Sign-in and Backups steps' links into Settings now show a "Back to the guide" bar there, as the
  first records' and the phone's links into Sources do, so every step that leaves the guide has a way back (#1762).
  Turned on from there, backups are said on the bar: "Backups are on", beside the way back.
- Scrolling down a page with charts no longer gets caught by them: the wheel over Labs' pinned time axis (and the
  heatmap's) always scrolls the page, a wheel within half a second of the page scrolling keeps scrolling it even over a
  chart, and a chart showing everything passes a scroll down on to the page (#1763). A wheel from a resting pointer
  still zooms a chart; Ctrl+wheel and a pinch always zoom, a drag pans and a double-click resets.

Costs' empty state: the note about banks, cards and HSA accounts is centred with the text and list above it, not left in a narrower column (#1765).

- Link a record and Attach a document: the word “null” no longer stands under the title, and their words stand off the
  dialog's edge; a records request's letter and an off-site copies test no longer say “null” either (#1766)

The sidebar's last Manage links are no longer left under its sticky foot (Add and your menu) at 200% text: the column now scrolls clear of the foot's real height.

- Sources → a scanned read's check card: a page picture that failed to load is asked for again when the card is drawn next,
  instead of saying it can't be shown until the page is reloaded; with two scanned reviews open, each keeps its own
  pictures rather than downloading the other's again at every decision (#1833).
- A lab day's drawer no longer says a value typed at import with an empty value: when no result of the day has a row of
  that name any more, its line is left out (#1834).
- Sources → a scanned read's check card: turning a phone or resizing the window across a phone's width draws the
  crops again in the layout that width takes, focus kept where it was; they kept the old layout until the card was
  drawn again (#1835).
- Scanned lab results → the check card: a report detail changed (the date, the ordering provider or the specimen) now
  shows what you typed, with what was read beside it as "Changed from … by you", as a changed value does; it used to
  show the value as read, with only "Changed by you" (#1839).
- Sources → Import history: Undo is refused, in words naming the document, while a bill on Costs names one of the
  import's documents as its file, a payment typed in another time names it as its receipt, or a record of another
  import links it; it removed the file and left them naming one that was gone (#1861). Delete on Documents already
  refused those.

Importers refuse a date or number written in non-ASCII digits, such as Arabic-Indic ones, like any other malformed one, instead of storing it as written.

- Sources → Portals and health plans: Disconnect with "Remove them" now says how many imports it kept because a bill
  or another record still uses one of their documents, and points to Import history, where each one's Undo says what
  uses it; it skipped them without a word (#1872).
- A document kept its Kind, From, tags, note, Kept at and filed state only until a rebuild of the setup build or the one-time re-keying of older connected records gave its record a new key; its catalogue row now moves with its corrections (#1879).
- Documents: downloading several documents as one zip now includes each HTML record's pictures and stylesheets, so it opens styled and with its pictures (#1881).
- A saved import keeps its Add as documents offer for the PDFs and pictures it set aside, on the done card, as on a failed or cancelled one (#1887).
- A settled import card whose Add as documents offer is still open now stays when another Sources group is shown, so the offer isn't lost by looking at Documents first; it goes once the offer is used (#1888).
- Add as documents: a second Add of files already added (from another tab) now says so, rather than that the upload doesn't hold them (#1889)
- Documents: a file dragged over the Documents tab now says “Drop to add documents to …”, as Sources → Documents does, since it opens Add documents (#1890)
- A record whose text holds half of a character (a lone surrogate, such as a portal message cut mid-emoji) no longer
  makes its import or load fail: the half character is kept as the replacement character, U+FFFD (#1892).
- Undo of a removed follow-up, records request or medication of your own links its documents to it again; before, they were left unlinked (#1897).
- A document linked to a record that is hidden on the Timeline now says "A record hidden on the Timeline" in its Linked records, not "A record that's no longer here", and still counts as linked on the Documents page; showing the record again brings the link back (#1905).
- A change that failed part-way (a document's Delete, say) could leave the pages showing it until the next change; now they show what was saved (#1909).
- Sources → Phone and watch's "Received" and the records page's "Watch and scale synced" no longer move when the
  phone sent nothing: the receiver notes when each upload came, beside the summary, and a summary written again
  without one (a restore, a re-encryption, a catch-up) leaves that time as it was (#1914).
- README: the security list no longer says a copied data folder gives nothing away; it names what stays plain (account and profile names, settings with no health information) (#1922).
- A lab result dated on a day no calendar has (2026-11-99) no longer makes the visit summary's preview or PDF fail when its Trends
  include that lab: that result is left out of the trend (#1930).
- Medications: retitling two listings together in a chain no longer puts two rows of your changes or supply settings on one medication key, and undoing a chain or a swap now puts both rows back (#1942).
- Phone receiver: blood pressure and temperature readings from another Life Dashboard sender now show as "Another app:"
  and that sender's name, not as Health Connect's; the Android app's and the iPhone's are labelled as before (#1943).
- Phone receiver: daily steps, distance and calories from a second Life Dashboard sender are kept apart from the phone's,
  so neither sender's upload counter keeps the other's days out; a day both sent shows the Android app's, never the two
  added (#1944).
- Timeline: when a phone turns, the row that has focus stays in sight once the rows above it have taken their heights, not under the top bar (#1948).
- Labs: a urine test with a blood test's name, such as “Glucose (UA)” or “Potassium (urine)”, is no longer explained
  or linked as that blood test. A lab with a code is found by its code alone, so a test coded in a way Sanguity doesn't
  list yet has no explanation or link until it's listed (#1951).
- Labs: results coded in the common other ways for glucose, HbA1c, kidney, liver, blood count and clotting tests keep
  their explanation and MedlinePlus page (#1951).
- Imports: a coded lab test Sanguity's list doesn't know by its code, such as a urine creatinine named “Creatinine”, is
  no longer named and charted as the blood test of its name: its name says its code, “Creatinine (LOINC 2161-8)”, the
  import's review never offers the blood test's chart as a sure match for it, and a FHIR export sends it with its own
  code. Results imported before keep the charts they're in until their import is undone and imported again. A blood
  test coded in a way the list doesn't know yet gets a chart of its own for now; adding the common other codes to the
  list is planned. A spreadsheet with one test code under two names or in two units is no longer refused whole (#1954).
- The Overview's headline and Labs' no longer count a result its report flags without saying which way (◆) as outside its reference range: a draw with one says "…; 1 is flagged on its report", as a lab day's drawer does (#1955).
- Costs: a payment's payee or memo from a payments spreadsheet, a Firefly III export or an OFX or QFX file no
  longer keeps a long number such as a card or account number: a run of 9 or more digits is kept as "…" and its last
  four, as a QIF file's already was, and so is a run of 5 or more digits in what it was paid with, from a spreadsheet
  or a Firefly III export. A spreadsheet uploaded again still finds the payments an earlier upload of it saved. (#1956)
- Import history: long numbers joined by underscores or dots in a payments file’s name are now masked to their last four digits, checked on the name without its extension, and dates in the name are kept. Names saved before this are shown the same way (#1956).
- Records: at 400% text on a wide screen, the period bar's buttons (such as 90 days and 30 days), the More… button, and the custom date inputs now wrap onto rows inside the screen instead of running past the right edge, and `presetsFit()` detects wrapped preset buttons before keeping full labels (#1957).
- Medications: logging, changing or removing a dose now updates the kept records in place after saving, so reading supply counts afterwards no longer puts the records together again (#1959).
- Medications: a supply counted from an early refill now says how many days carried over from the fill before in "Where it's from" (for example, "plus 4 days left from the fill before", #1960).
- A medication's supply now shows a count the person noted on or after its latest fill, not a days' supply that had already run out: a fill on Nov 16 for 30 days with 90 tablets counted on Dec 18 reads as the count, not "counted to Dec 16", and a fill from October no longer drops off the card (#1961).
- Imports: a FHIR file with one lab name in two letter cases under the same code and unit (for a test Sanguity's list
  doesn't know) folds them into one series instead of refusing the whole file (#1962).
- Imports: a UTF-16 or UTF-8 spreadsheet whose 16 KB detection read cuts a multi-byte character (such as an emoji or
  accented letter) no longer fails detection or falls back to cp1252 (#1965).
- Phone receiver: glucose readings and cycle records from another Life Dashboard sender are now kept as that sender's,
  and its cycle records show as "Another app:" and its name, not as Health Connect's; an iPhone's show as Apple Health's,
  as its other readings do, and the Android app's are labelled as before (#1966).
- Phone receiver: glucose readings and cycle records an iPhone sent before this version are now kept as the iPhone's
  too, once, when the receiver next starts, so a day it was updated on counts all its readings and one corrected on the
  phone replaces the old (#1966).
- Records: clicking a tab while the page is still loading no longer saves the default view over the profile's saved view; `save()` now waits until `restore()` has run (#1968).
- Records: picking a period while the page is still loading is now kept and saved once the saved view has been restored (#1968).
- Calendar feed: C0/C1 control characters (other than tab) and direction controls are now dropped from event text,
  and medication reminder names in Full feeds drop them too, so an imported name or title can no longer make the feed
  unreadable in strict calendar apps (#1970).
- One-click updates: when rolling back or stopping a stuck update whose old and new compose files define different services, stop only the active compose file's services with `docker compose stop` and stop running or restarting containers missing from it directly with `docker stop` only when their service belongs to the old or new compose file (never touching `updater`, `setup`, or unrelated containers sharing the project label), so services missing from the restored compose file no longer cause `no such service` and leave containers running (#1971).
- Documents: an Inbox row that carries a suggestion now keeps its checkbox, title and Mark filed button on one line and
  lines the “Suggested: …” line up under the title column (#1973).
- Profiles: the avatar initials skip punctuation instead of taking the first character of each word as typed, so
  “Demo (fictional)” shows “DF” instead of “D(” (#1974).
- Profiles: an all-emoji profile name now shows its first emoji in the avatar circle instead of “?” (#1974).
- A lab day beside the page, with lab units chosen (SI or conventional): each test's name has its room again, and its ?
  can be clicked. The line "Reported 12.5 g/dL, ref 13.5–17.5" took it, on a laptop almost all of it. On a
  large phone the names have the width of the screen, as on a smaller one (#1994).
- The records page no longer downloads the records twice when the server is slow to say who is signed in (#2014).
- Unraid template: built-in HTTPS's and the sharing port's fields, left empty, were published on a port Docker picked.
  The template no longer has them; its requirements and `deploy/unraid/README.md` say how to add either port. A container
  installed before keeps its fields: edit it and remove the empty ones (#2019).
- A first start stopped just as it made the encryption key can start again: it left an empty key file, and every start
  after that refused. An empty key file now gets its key, unless there's a database beside it, whose key is wanted
  back (#2027).
- A new profile is saved together with its owner, or not at all. One stopped halfway belonged to nobody, so no one
  could open or delete it in the app (#2028).
- Importing a MyChart export stops, and says so, when one of its files can't be opened or read, such as after a disk
  error. It went on without that file, so the import looked whole when it wasn't. A damaged file is still left out
  with a note (#2029).
- An **Export everything** zip can be loaded on a profile's import page again when two of the profile's imports share a lab
  test or a day: two lab spreadsheets, or one and a result typed in, had it refused ("key … is used twice"). Every
  record comes back. Lab results of one day from two imports are one lab day there, also when the zip is loaded with
  `server.manage import`, whose lab days counted each other's results; a lab day you moved, renamed, merged or hid stays
  its own (#2041).
- An **Export everything** zip of a profile with an Apple Health import is read as Sanguity's own on the import page. It was
  read as Apple Health, and everything else in it was left out. The review now also says that the export's watch data,
  home readings and settings (its emergency card among them) aren't added by an upload (#2042).
- Phone receiver: steps, distance and calories an iPhone sent before this version are now kept as the iPhone's too, once,
  when the receiver next starts, so the day it was updated on, and any earlier day the iPhone sends again, shows the
  iPhone's newest figure and not the one from before (#2043).
- The update steps for CasaOS and for a TrueNAS custom app say to change the image's tag: those apps stay on the
  version their file names.
- A one-click update gives the new version the 20 minutes it says to upgrade a large database. It could be called
  unhealthy after about 3.
- Someone running a prerelease, such as 0.4.0-rc.1, is told when its release is out.
- On a release install, About's commands no longer name a file the README has you save under another name.
- A first start by hand on a new data folder no longer says it couldn't write its settings.
- Medications: on a phone, a medication running low keeps its whole name on Supply, with the count under it.
- Add a medication, a follow-up, a records request or a relative: what's missing is said under its field, which is
  marked, not at the foot of the form, How often's too. A new password refused is said the same way.
- Deleting a profile says the files uploaded to it go too; only the exports kept elsewhere and older backups stay.
  Deleting a document says it can't be undone.
- Lab names, milestones and visits counted as workouts: each row is named, so a screen reader says which one Remove
  this row removes.
- Share link: in a lab's history, the Reference range heading is over its values.
- In a high contrast theme, Add in the sidebar shows its + and arrow again.
- The time zone setting, the visit summary and an Apple Health import name the right tab or page: Body and activity,
  not Health; key labs on the profile's page, not Settings. Labs with nothing to draw says "in this period", as the
  rest of the page does.
- Journal: when two people change the same entry, Load it again shows what the other person changed and every version
  of what both changed, to choose from. Nothing typed is lost, also when the entry changes again, a photo was removed
  or its kind changed. Deleting an entry someone changed meanwhile is refused, with a button to load it again.
- Journal: a new mood entry saves only what was rated, Mood, Energy or both.
- Renaming one scan renames only that one, unless the similar ones are ticked.
- A document's Details: a tag typed but not added is added by Save.
- A document held by two records keeps its Kind, tags, From and note when one of them is hidden or merged.
- Add documents: Escape, a swipe down or ✕ asks before files chosen or pages scanned are dropped, and Cancel stops an
  Add on its way.
- Search on the Timeline and in the palette finds a document added since the same words were last searched for,
  without a reload.
- Checking a scanned lab report: a correction being typed stays while another value is confirmed.
- Payments files imported with 0.3.7 stay after the update, until their import is undone.
- Downloaded and zipped documents keep the vowel signs in their names (Hindi, Thai, Tamil, Arabic), and a family emoji
  in a title, From or note stays one emoji.
- Lab spreadsheets and Type records in: a value with more in it than a number, its unit and a flag ("1l.9", "9 or 90",
  "1.5 x10^3") is kept as text and named in the notes, not cut to its first number and charted. Results saved from a
  sheet before keep their old value until that import is undone and the sheet added again.
- Lab spreadsheets with tabs or semicolons: "1,250" is read as 1250 or 1.25 by what the file's other numbers show.
  Where they don't settle it, it's kept as text and the review says so.
- Lab spreadsheets: where two columns could be the same part of a result (Result and Value, Date Reported and Date
  Collected), the review says which was read and which were left out.
- An import's review shows its notes open when they say rows were skipped or not read.
- Lab spreadsheets and Type records in: a reference range in brackets, "(0-4)", is read, and a range with numbers that
  can't be read is named in the import's notes.
- Lab spreadsheets: a column with a result's status or a patient's name, id or birth date that isn't read is named on
  the review, with how many rows are marked cancelled, withdrawn or entered in error, and with a line to check whose
  the results are where a patient's column has more than one value.
- C-CDA documents: a result such as "1,250", kept as text because its comma could be either kind, is named in the
  import's notes.
- A newer result given in words is a test's latest on the Overview, Labs' Latest and share links. An older number is
  no longer called its latest; where that number was flagged it is still said, with its value, flag and date.
- The Overview's and Labs' headline counts every result of the days it names, and of two results of one test at the
  same time the flagged one is read.
- A result a spreadsheet or PDF report calls critically high or low says so beside its flag.
- A lab day's drawer shows a result given in words with its own words and flag, where the same test also has a number
  that day. A result flagged inside its range is read out as flagged on its report, and one result is no longer said
  to have "stayed" in range. With one lab on file, Labs' Chart shows it.
- Opening a tile or Open Costs on the Overview no longer changes the period on the other tabs, and the Weight tile's
  line starts where its number's comparison does.
- Import: lab results and reports their source marks as cancelled, withdrawn or entered in error are left out, and the
  notes say how many.
- Import: an older export no longer puts back a lab value a newer one corrected, where the files say when each was
  changed or made. The review names each result it updates, old value and new, with a box to leave it as it is, and
  says where nothing tells which is newer.
- Import: where a FHIR result has several reference ranges, the one for the person's sex and age is used; where that
  can't be told, none is, and the report's row says them all.
- Import: a result or problem that is in one FHIR upload twice, as first sent and as corrected, is read once, the
  newer. Two hospitals' records with the same number are both kept.
- Import: a lab's note on a FHIR result is among its comments, and a dose given only in parts is said in words ("2.5
  mg, by mouth, once a day"); the notes say when one couldn't be read. A panel's heading isn't counted as a result,
  and a result with no value starts no trend.
- Fix the date: a result moved to another day by hand stays there when its source corrects its value, and when that
  import is undone.
- Possibly the same result: one evening draw that a source writes in local time and another in UTC, a day later, is
  offered.
- Undo an import: the question says how many of its allergies, results, problems and other records a later import's
  file had too, and that importing that file again brings them back.
- Blood counts in cells/µL and in thousands (K/µL), or in units whose spelling Sanguity doesn't know, are no longer
  offered as the same unit.
- When an original and a corrected lab PDF are added together, the corrected value is kept, and the review says what
  it replaced. It also names the pages on which no results table was read.
- A test name printed on two lines in a lab PDF ("NON HDL" over "CHOLESTEROL") is no longer charted as the test its
  second line names: both lines are named as left out. "NOT REPORTED", "DUPLICATE" and "SPECIMEN HEMOLYZED" are no
  longer kept as results.
- Claims and payments spreadsheets: the review names the columns it didn't read, and payments marked declined, failed
  or cancelled are left out.
- Costs: a claim that several files of one upload give is counted once, as the insurer's latest word has it, whatever
  the files are called, and one voided and sent again under its own number counts. A claim voided after it was saved
  is updated when a later file says so. Estimates and prior authorizations in an insurer's file aren't counted as
  claims, and a claim the insurer reversed or voided no longer stays as not yet paid.
- Costs: a share paid in instalments that add up to it, or by the amount of its bill, is counted once; two pharmacies
  are no longer taken for one another; a share's HSA or FSA tag stays once its payment arrives.
- Costs: a bill's Its claim offers the claims around the date you type and keeps the one you chose, what a plan year
  leaves of a calendar year is named by its own days, and a plan year someone else changed is no longer saved over.
- Payments spreadsheet: contributions and deposits into an HSA are left out, also where only the category or memo
  names them, and no longer turn the payments into refunds; a deposit that was paid back is a refund.
- Type records in: a second copay of the same day saved on purpose counts.
- Appeals: one with no notice date says which date to add to see its file-by date.
- Insurance card: phone numbers with letters or an extension dial the right number.
- Emergency card and visit summary: where records of one allergy disagree, the worst severity and criticality is shown
  with the source that gives it, and what the others say beside it, one that calls it resolved among them. A severity
  that can't be ranked is said to be so.
- Two strengths of one medication that the records list as active are both current: on the visit summary, the
  emergency card's suggestions, share links and Medications. Each has its own name and the day it was listed, a
  sentence says that the records don't say whether one replaced another, and the medication is counted once. One
  prescription listed by two sources, or one strength written two ways, is listed once.
- A strength no longer on your newest visit's list doesn't end, rename or re-date one that still is, and isn't said to
  be stopped.
- A schedule that ended when the records stopped a later strength stays ended, with its reminders, until someone
  presses Turn on; the days between aren't counted as missed.
- A medication with a stop day still to come (a course of antibiotics, a planned stop) stays current until that day
  everywhere, unless it's on hold: Medications, its schedule, Supply, Household and the FHIR export. A planned stop
  can be moved sooner with Stopped taking.
- A medication you set to On hold or Completed no longer reminds you or shows in the calendar feed, also with a stop day
  still to come.
- Today and Household list a dose wherever its reminder goes out: for a medication your source no longer lists while
  the schedule you set goes on, and on the day a medication stops. Pressing Stopped taking ends both that day, and the
  calendar's entries for the times still to come.
- A medication your records have as stopped, completed or on hold no longer reminds you until an end date still to
  come, and one source's older list no longer keeps one going that another source says has ended.
- Stopped taking counts from the moment you press it, for a schedule in another time zone too, and a later record that
  only says stopped or on hold doesn't bring that day's dose back.
- A medication's schedule edited counts from the day of the change, or from the next day when that day's dose is
  already logged: the days before keep the schedule they had, and so does the supply count. One that was As needed and
  is given times counts them from that day, and the days before stay As needed.
- No "a dose is due" notification for a dose already logged, typed in or from the phone. One logged with no time of
  the schedule counts for a time still to come only within the half hour before it; when it may be another dose, the
  notification is sent.
- A dose the phone sent is matched to the medication taken that day and of the strength it names, one you typed in
  yourself or one your source no longer lists too, on Today, Household, Supply, the visit summary and in
  notifications.
- Correcting a logged dose that someone else corrected meanwhile is refused and says so, with Load it again. Today and
  Household read the doses again every two minutes while open, and logging a dose the phone has sent since is refused
  once, saying so.
- Household shows each dose's buttons once, says which medications are running low, and has Undo on a logged dose and
  on a follow-up marked done.
- For someone who can only view, the Overview shows a logged dose on its own row. Doses say which time zone a time is
  in when it isn't yours.
- Reference ranges on the visit summary, share links, What's new and visit prep are printed with the digits they have
  ("1.005–1.03", not "1–1.03"), and a very small change is no longer "+0".
- Visit summary: with nothing out of range, it says how many results came with no reference range. It and the lab
  day's PDF say which lines the PDF's fonts can't print, such as a name in Arabic, as the emergency card does.
- A record of no known food, drug or environmental allergies is said as that on the emergency card and visit summary,
  and isn't counted as an allergy on the Overview; each kind has its own line and sources.
- Emergency card: a high criticality is said with the allergy it's recorded for. The suggested blood type says when
  another result gives a different one, and neither it nor the weight comes from a day still to come.
- Share links: a medication that's no longer listed says the day it last was.
- Apple Health: a medicine stopped or a condition resolved since your last export is offered as a change when you add
  the newer one. An older export never puts it back, and where Sanguity can't tell which is newer, nothing changes.
- MyChart exports: medicines, problems, allergies, vaccines and family history in the visit records come in, each
  once, as the newest visit that has it says. Two health systems' entries are never taken for one, and a visit's file
  added by itself gives the same records as the export it's from.
- MyChart exports: a medicine on an earlier visit's list but not on the newest one in the same export isn't counted as
  current. Its record says when it was last listed, and the import's notes name it and say what to do if it's still
  taken. Where the records don't make it certain, it stays current; listed again in a newer export, it's current
  again.
- CareSpace exports: allergies, vaccines and family history come in where the health summary has them as entries.
- MyChart, CareSpace and C-CDA files: the notes name each section that isn't read, with how many entries it has.
  Entries the records withdraw or mark as entered in error are left out.
- C-CDA documents: a medicine with two schedules from the same day (insulin in the morning and at bedtime) keeps both,
  and two tests of one name with the same value at the same time (glucose in blood and in urine) are both kept. The
  same lab value measured twice in one day is two results, from CareSpace and MyChart exports too.
- A medicine one source lists twice from the same day, with different directions, has each listed on the visit summary,
  the emergency card's suggestions, share links and Medications, with a sentence that the records don't say whether one
  replaced the other. Only one was listed.
- A reminder no longer ends because of a course of another strength that was over before the reminder begins, such as
  one in a second hospital's file.
- A medicine whose records give 9999-12-31 as its end, some systems' way of writing "none", is read as one with no end.
  Beside another strength it could hold up dose reminders, for other profiles too, and the calendar feed.
- A course of another strength, completed on its end date, no longer takes a medicine still listed as active off your
  current medications when both have the same directions.
- Weights and temperatures are read by their unit: a CareSpace temperature in Celsius is no longer charted as
  Fahrenheit, nor a weight in "kgs" or ounces as pounds. A weight in a unit Sanguity doesn't know is left out, and the
  notes say so.
- Fix date on a lab draw or a report moves its results too: Labs, the visit summary, share links, visit prep and the
  lab day's PDF say the date the Timeline does. Dates you fixed before this update move their results as well. A draw
  already on that day stays as it is, a report you dated on its own stays there, hiding or showing a draw or report
  never changes a date, and Undo puts everything back.
- Putting one lab result on another day no longer moves the other results of its report or draw, and a draw no longer
  stays on the Timeline with nothing in it.
- Merge with… no longer hides a document without saying so: it's refused when one of the two documents couldn't be
  shown, unless they're the same file. Records merged before stay merged; each says that its other document isn't
  shown, and Undo brings it back.
- Hiding a lab draw leaves a report you'd moved to another day on the Timeline. Draws hidden before this version keep
  hidden what they hid.
- Visit prep says so when a result's fixed date was changed since it was added, rather than that it's no longer in the
  records.
- A visit you typed in stays a visit, whatever its title ("Results review", "Lab follow-up"), and one moved back to
  Visit no longer says it wasn't one.
- Two brothers with no name in the records stay two in Family history and the visit summary when anything tells them
  apart, and the newest record says whether a relative is living.
- A share link that ends on a date shows each medication as it was that day (name, dose, strength, status), in the
  medication log too, and no later stop, hospital stay's end or target. Its page says the day the medications are as
  on. A change you typed in since is still shown, and the form and the link's page say so.
- A share link shows a one-day visit's date once, instead of "Feb 14, 2026 – Feb 14, 2026".
- A change to a profile's settings asks for the editor's role again at the moment it's saved, as every other change
  does, and a create sent twice is answered with the first's reply only while the person still has the access it was
  made with.
- An uploaded file with a value of the wrong kind (a list where text belongs) is refused at the review, naming the
  field, and a file saved earlier with such a value no longer stops the profile's pages from loading.
- Invisible control and direction characters are left out of a new account's username, as they are of a profile's
  name; the name as it was typed still signs in. Accounts there already keep theirs.
- An allergy's reaction saved as one text is shown on the Overview and the emergency card.
- The records page says when your settings, watch data or cycle tracking couldn't be loaded, with Try again. Without
  your settings, results your reports flag are still said to be out of range, and that there may be more.
- The records page says it's loading, and opens without waiting more than 2 seconds for what's new or the
  explanations.
- Records kept on a device open while the server is off or restarting behind a proxy, and stay open until it's back;
  they go as soon as the server says the sign-in has ended.
- Household, Settings, the profile's page, Sources, Getting started and Help say when Sanguity can't be reached,
  instead of staying blank.
- When your sign-in has ended, saving says so on every page, with a link to sign in again in a new tab, and with no
  connection it says so in plain words. What you typed stays, and Save works again after.
- When someone signs in, a page left open first makes sure it's still you before it saves or is shown again. If
  someone else has signed in, the page closes with what was typed.
- A page left open while Sanguity was updated offers to load again.
- What's new and an import's card link readings taken at home to Body and activity, where they are. Data from an
  iPhone is no longer said to come from Health Connect.
- Body and activity no longer prints "null" above the workouts when no workout rule is set.
- Signing out also takes the names of labs you switched to a table out of the browser.
- An address ending in a stray % opens its page.
- A restore cut off part-way (a power cut, a kill) is noticed: Sanguity doesn't start on what is left, says where your
  data is, and running the restore again, or `restore --put-back`, brings it back. That folder is never deleted
  meanwhile.
- Backups and off-site copies go on after the server's clock was ahead for a while: ones dated in the future don't
  count as the newest, and Backups says so.
- A full disk, or a save that waited too long for another, is said in words instead of "Internal Server Error".
- Backups says which folder it couldn't read when a backup fails on that, and how many files a backup lacks because
  they're gone from the data folder. An export's README.txt counts them too.
- Check a backup shows the backup's own time, the same as the list, and why it has no phone and watch data. A backup
  with a damaged manifest, or a database that isn't the version it says, is refused in words before anything changes.
- The watch receiver, stopped while it puts a restored backup's data back, goes on at its next start.
- Several starts or commands at once on an older version's database no longer stop on an error.
- The command line says in words what is in its way: no room, a missing path, a number that isn't one, an unreadable
  key file. Off-site recovery says when the key envelope is damaged, instead of that the words are wrong.
- Labs' charts, share links and the visit summary's charts say a lab's reference range also when every result is past
  its limit and the range itself is off the chart's scale.
- Labs, Compare: the line under the heading says in words where in its range each lab's latest result is ("in the
  lower third (20%)", "above it (117%)"), and the band keeps its name in larger text.
- Labs, Latest: the columns' names stand over their columns; on a phone, a line says what the two pictures under each
  lab are. Two results of a lab no longer draw a lone dot in place of a trend.
- Screen readers: Labs' headings have each lab's name alone, without its Rename button, the Timeline has a heading for
  each month, and a question such as Discard your changes? no longer has the error before it inside it.
- The Overview's steps calendar says each color's steps beside it.
- A problem or allergy whose record says "entered-in-error", with hyphens, is left out of the Overview and Search
  records, as one spelled with spaces is.
- What a test measures: valproic acid, tacrolimus, cyclosporine, beta-hCG and hs-CRP say their main use, and fasting
  glucose says water is allowed.
- A medication's drawer lists its newest pharmacy fill first, each date once, under its schedule and supply. An ⓘ
  beside Current says what the bars, triangles and lines in the 6 months strips are, and days left that are counted
  from a fill's quantity say they're by the schedule and the doses logged.
- Add a medication says that Started is filled in with today's date.
- Forms: a choice to tick (It has stopped, As needed, Extension used) shows an empty box before it's ticked.
- On a phone, a tap no longer leaves a tooltip over what it opened, and Search no longer shows the switch for the "/"
  key.
- A profile with no records no longer offers a period over its empty tabs.
- Undoing an import says first that a records request linked to it stays marked received.
- Read lab results from this…: on a server without text recognition, a scanned PDF says that's why it can't be read,
  not that no words were found.
- FHIR export: a record of no known allergies (or no known drug, food or environmental ones) goes out with the code
  that says so, unless the records or the emergency card name an allergy. Each document's file is named by its date
  and title with its extension, so it opens.
- Visit summary: Add a question, Add a note and Add from since the last visit no longer touch each other, and the
  preview heads the count of a lab's results "How many since".
- Share link: a very long test name wraps in Lab results instead of running past the table, or over the result on a
  phone.
- A document filed without choosing a Kind can get one from a document rule. Those filed before this update keep
  Other. Undo of a document rule works also when the rule's tag was deleted in the meantime.
- Two visits merged: when the first names no clinician or clinic, the second's show under its title. A share link
  shows them only when the second visit's own day is in the link's dates.
- Cycle tracking: a day marked "none" in one app keeps the flow another recorded, of two apps' flows the heaviest is
  the day's, and a period two apps logged with different dates is shown once, with each app's own dates.
- Body and activity: a sleep stage the watch didn't send is no longer said as 0 minutes, average steps a day leave out
  today, and a reading typed in says how to put it right.
- Names in Arabic, Hebrew and other right-to-left scripts read in their own direction. The day and month in a date's
  badge (Up next, Latest imports, Medications, shared visits) follow your date format.
- A claim's details show its day without a time, and explain "Denied" and "Provider denied" each as itself. Workout
  rules say "Match a pattern".
- Search finds "what I owe", "undo upload", "caregiver", "family access", "how I feel", "next appointment", "upcoming"
  and "download my records".
- Type records in: after a home reading is saved, its form is ready for the next one.
- Costs: importing again a file whose amounts were read wrong (1.250 as 1.25) corrects the claims and payments saved
  from it, none added twice. The review lists each; nothing else about them changes.
- Costs: the review of a claims or payments file says when amounts are in another currency, as Costs converts none.
  "1.250" in a file with decimal commas is read as 1,250, and an amount an insurer's file writes as text ("$1,250.00")
  is read; one that can't be is said.
- OFX, QFX and QIF files: the review says when most of the chosen payments read as refunds, as some cards write
  charges as plus amounts.
- Loading an export leaves out a plan year that overlaps one the profile has, and says so.
- Costs: a limit with cents to go is no longer said as reached, refunds above what you paid are said in the headline,
  and one claim reads "1 claim". Add a bill's file has the same button as other forms.
- Appeals and disputes: Undo of a removed appeal links the next level to it again; a date past your own days says so;
  a letter draft for an external review, a hearing or a court says "the decision"; an approved dispute says its bill
  still counts as typed in; disputes of removed bills show their amount and reference.
- Getting started: Type records in, offered after a refused file, keeps the way back to the guide, and the Backups
  step reminds you to copy the key if you haven't.
- Sources → Waiting for you: where two payments came from reads as one sentence, "Both from a payments file you
  uploaded" when it's the same for both.
- The profile's page: the line over Emergency card, Export everything and Activity says who can see or use that page.
  Deleting a profile says when the page now shows another of yours.
- Household: a long profile name wraps instead of widening the page, and the arrow beside it keeps its shape with
  large text.
- Targets of your own: a measure with no target shows Add a target instead of its empty fields.
- Settings → Install → About no longer says a new server's settings were taken in by 0.2.0, and says the sign-in
  provider's secret and the notification token are set in Settings, or kept with the deployment.
- The released image carries Leptonica's license beside Tesseract's and Sanguity's own, in `/app/licenses`.
- Costs: a payment you link by hand to a claim for part of your share leaves the rest counted as not yet paid ($100 paid, $150 left), on the claim, in the year's figures and in the HSA and FSA totals; before, the whole share was taken as paid. Several linked payments add up, a claim whose bill asks less is paid once they reach the bill, and another payment that is exactly what's left settles it. A bill for only the balance doesn't hide what's still owed, and a refund you link is taken off what was paid.
- Costs: a payment linked to a claim keeps its link when it turns out to be a copy of one already here.
- A document you added on Documents no longer says "From the import", nor do results typed in from a document or a bill you typed.
- Type records in: "Saved 1 result" is said once; the notice beside it names what was added.
- The visit summary says a range of your own is set under Labs and ranges, not Settings; Medications' link to the time zone says Settings → You → Display.
- A share link's empty section says there's nothing in this period, not "in this range".
- "Colored" is spelled one way in the words about ranges.
- A document's note, title, From or Kept at with spaces or line breaks at its start is saved like any other, not refused as someone else's change.
- A document filed with no Kind chosen can still get one from a document rule.
- Body temperature says °C is chosen under Settings → You → Display → Units, and Costs says "1 of 15 claims doesn't say".
- Wallet card: when it can't hold everything, care team, insurance and key documents give way first, then the longest of the rest; critical alerts and allergies last. Each section says how many lines are on the full-page card only, and a one-line section such as the blood type isn't given up where that frees no room.
- A schedule set before the records stopped a later strength ends on the day of the record that says so, not at an end date still to come, on Today, in Household, reminders and the calendar.
- A schedule someone set, changed or turned on goes on past a stop or a planned end the records gave then, and ends when any strength taken then stops since, or a later record says one stopped, also with three strengths or more.
- Supply: Remind me gives no "running low" for a fill or count from before a strength was stopped, unless the fill was of a strength still current, until a later fill or count, or until the schedule is set or turned on. It waits too where the records say the strength stopped and not when. The page says which.
- Where a strength is listed as current and a later one was stopped, Medications, the visit summary, the emergency card's suggestions and share links give the day it was listed and say that the records don't tell whether one replaced the other.
- CareSpace, FHIR and Apple Health records: a medication left out for having no date is named in the import's notes, with what to do. These notes, C-CDA's and MyChart's too, name the first 20 and say how many more; CareSpace's, FHIR's and Apple Health records' say when there is a date that Sanguity can't read.
- A result a FHIR, C-CDA or CareSpace file calls critical, or a spreadsheet or PDF report marks "Critical", "AA" or "Panic", says "critical on its report" beside its flag, and the FHIR export says so too. Importing a file again asks nothing about results already here; for a file imported before, undo that import first, then import it again.
- Hemoglobin from a urinalysis, or a stool or fluid test, has a chart of its own ("Hemoglobin (urine)"), as glucose and blood cells do. Results added before stay on the chart they are on.
- A lab's panel: "Inside own range" no longer counts a result given only as above or below a number that may be in or out of its range, and says how many there are; "Latest inside its range" says "None for certain" where only such results could be.
- A draw with one result, outside its range, is "The one result from the … draw", not "1 of 1 results".
- Labs, Compare: the table, readouts and chart say "over 100%" or "under 0%" for a result just past its limit, not 100% or 0%, as the line above them does.
- Importing a file again adds no second copy of a urine, stool or fluid result added before those had charts of their own, also once that test was matched to another (but one whose name alone doesn't say it, a plain "Creatinine" with a urine code, is added once more on its own chart: undo its import first, as the upgrade notes say); and a new result with the same time and value as one of another specimen is added, not left out.
- A request, health link, sign-in answer or uploaded file nested too deeply is refused in words. JSON sent to the
  server is held to the same size at every address; photos and uploads keep their own limits.
- A request with NaN or Infinity where another value belongs is refused as any wrong value is. Settings: a value of
  the wrong kind, or a number too large, is refused in a sentence.
- Health summaries (C-CDA) in a text encoding Sanguity doesn't know say so instead of stopping the import with an
  error.
- Phone uploads: readings from a phone in a time zone the server doesn't know are kept, their days in the last one
  known; one that names a deleted record in an odd way is answered, and the rest of it kept.
- Body temperature: an impossibly large reading is left out, and no longer stops the updates of Body and activity or
  an Apple Health import.
- Import history: undoing the import of a Sanguity export also takes back the corrections it put in the profile (records
  hidden, renamed, dated, merged or moved to another category, same-result decisions, Costs marks, lab name matches and
  answers) and its changes to medications (hidden, stopped, edited, supply settings), on records that were there before
  it too. One you changed since stays, and so do the journal, doses, reminders and bills it brought. An export that brings only corrections is now listed there, to undo, and the
  review, the result and the Undo's question say what goes and what stays. Imports saved before this keep theirs
  when they're undone. When a merge you made shows one of an import's documents on another record, the refused Undo says
  to undo that merge first (#589).
- Uploading files: an import's review checks a file's fields more closely, and names one it can't read (#2105).
- Import history: Undo of an import works in more cases, and says when it can't help (#2105).
- A medication started again after a stop: a share link says when it was stopped and started again, not its first day alone,
  and its page here no longer lists its status as Stopped.
- Medications: one stopped, started again and stopped once more is no longer listed as taken when the records list it
  from a day between the two. One wrongly still listed shows as stopped after the update; its reminders had ended already.
- Medications: stopping one that the records listed again the day after a stop no longer saves overlapping times, which
  kept the profile's export from being imported. Times saved that way before are put right, and an export already made
  with them can now be imported.
- Medications: Started again now works on the same day the records say it was stopped. If you pressed it before the
  update and nothing happened, press it again.
- Medications → Today and the Overview: a medication whose schedule gives no dose today (one taken only on Mondays, on
  the other days; one that starts later) says "Not today", and one whose schedule is paused "Paused". Both used to say
  "Any time" with Mark taken, as one with no schedule does.
- Medications' list says from when a schedule line counts when it hasn't begun, and until when one with an end does: on
  the day a schedule was changed, the old times and the new ones read as if both were to be taken every day.
- Emergency card and visit summary: a record such as "No known drug allergies except penicillin" is listed among the
  allergies, in its own words. Beside another clinic's "No known drug allergies", or any other allergy, it could be left out.
- Emergency card: a line added from an allergy no longer says "Not in the records now" once the allergy is suggested in
  fuller words, with its criticality or what another record says, as after an update from 0.3.7.

### Security
- Health Links: a link's size limit also counts what its files unpack to and what reading them takes in memory, and an answer that
  breaks off is refused (#94).
- Backups are sealed with the encryption key, so Check a backup and a restore notice when one isn't as it was made. A backup from
  0.3.7 or earlier has no seal: Check says it can't tell, and a restore asks first (`--unsealed` in a script) (#200).
- Check a backup and a restore also look at the names a backup's database gives the files stored with it (journal photos,
  insurance cards, uploads, a phone's folder), and refuse one with a name Sanguity never gives a file.
- Phone receiver: at most 256 connections at once, the start of a request within a minute, and an upload is refused when reading it
  would take far more memory than health data does. When the disk is nearly full it answers 503 and the phone tries again later, so nothing is half kept (#222).
- Uploads: a zip that isn't packed as zips usually are, one that lists far more files than an upload can hold, and a picture in far
  more pieces than a picture has are refused before they're read. The process that reads files gets only the settings it needs
  (#1186).
- Pressing Enter on the sign-in page before it had finished loading could put the user name and password in the
  browser's address bar and history; the form now never sends them that way (#1321).
- Setup opens the install's folders by their own names only, and says so when one is a link (#1523).
- Access is checked again as each change is saved, so a change to who may use a profile, or who is an admin, counts at once (#1565).
- Releases: each image now has a build attestation, so you can check that it was built from this repository by its
  release workflow (`gh attestation verify oci://ghcr.io/sanguity/sanguity:X.Y.Z --owner sanguity`), and each
  release's notes end with its images' digests (#1598).
- Phone receiver: an upload nested thousands of levels deep, sent with a profile's phone secret, signed or as a bearer,
  stopped the receiver (and in the all-in-one image the whole app): the app's image gives each request 1 MiB of stack,
  and reading the upload ran out of it. Any upload nested past 64 levels is now answered 400 before it's read, and
  nothing of it is kept (#1701).
- Names show as typed: a right-to-left override (or another invisible direction control) in a name no longer turns its
  letters round, so a medication's name on a share link's page can't read as another. They're left out of a
  medication's fields as they're saved and of what a share link sends, and every page leaves them out of what it shows,
  so names stored with one before show as typed too; Arabic and Hebrew names are kept as typed (#1747).
- Host check: a saved row of public addresses that couldn't be read back was taken as none set, which let requests at
  any name through. The addresses last read now stay in force, and the log says so once; with none read before it,
  only localhost, an IP address and this network's own names are answered until they're saved again, and the sign-in
  page says why (#1748).
- Sign-in and security: confirming the authenticator app, making new recovery codes, adding or removing a passkey, and
  linking or unlinking a sign-in provider are refused once their session has ended (a password change elsewhere, an
  admin disabling the account) while the request was being checked, as changing the password already was: a removal
  or an unlink from such a session no longer takes away a way in or signs its person out (#1750).
- Journal entries, family history and profile names are saved as typed too: a right-to-left override (or another
  invisible direction control) is left out of them as they're saved, put back from Export everything, or named at
  setup and on the command line, and the edit boxes, the profile menu and message lines show ones stored with it
  before as typed (#1818).
- Documents: a deleted tag's Undo is now signed for its profile, so an editor can't send a made-up or altered one to
  put the tag on documents it was never on, or bring back another profile's tag; such an Undo is refused in words and
  nothing is changed (#1880).
- Built-in HTTPS, the sharing port and the phone receiver now limit how long a connection may take to send a request
  body or to take an answer, and close it past that. A small body that doesn't all arrive is a plain refusal. Trusted
  proxies for the receiver and the sharing port take no network wider than an IPv4 /8 or an IPv6 /29 (a private IPv6
  network at any width); a list saved before keeps the entries that pass, and each start says what was left out (#1964).

### Upgrade notes
- If the `build` or `web` folder in `DATA_DIR`, or `public` or `keys` in `WATCH_DIR`, is a link to another disk, setup now stops and
  says so: mount that disk's folder there instead (#1523).
- Built-in HTTPS on a release install: if you uncommented its ports in `compose.yaml`, put them in a file beside it,
  `compose.override.yaml`, before you upgrade. The upgrade replaces `compose.yaml`, and without them that address
  stops answering. The README's "Ports and other changes of your own" has the lines, and how to move a port you
  changed rather than added (`ports: !override`).
- CasaOS, and TrueNAS as a custom app: the app stays on the version its file names. Change the image's tag to `0.4.0`
  on all four services (setup, app, web, receiver). On TrueNAS, set `SANGUITY_DEPLOYMENT` to `truenas` too, so
  Sanguity shows TrueNAS's update steps.
- Your own `nginx.conf` on a release install: move its line from `compose.yaml` to `compose.override.yaml` too, or
  your copy is no longer used. And compare it with this release's, or the new Household and Help pages answer 404.
- Unraid: if the container has an empty "Built-in HTTPS port" field, edit it and remove that field, or Docker
  publishes it on a port it picks (#2019).
- Urine and other coded tests that were filed under a blood test's name stay on that test's chart until their import
  is undone and imported again (#1954).
- C-CDA files imported before 0.4.0 need importing again for a condition's or an allergy's second status, which the
  emergency card and the visit summary now show.
- A backup made by 0.3.7 or earlier has no seal: Check a backup says it can't tell whether it was changed, and a
  restore asks you to type yes.
- This update can't be made with one click: update by hand, as the README's Updating says.
- If you added an HSA's export with contributions, an insurer's file with estimates or prior authorizations, or
  overlapping payments files in one upload before, undo that import, then add the file again: Costs counts them right
  from then on.
- A critically high or low flag in a spreadsheet or PDF report imported before is shown once that import is undone and
  the file added again.

## [0.3.7] - 2026-12-12

### Added
- Settings → Install → General → This server: with checking for new versions on, a newer release now comes with its
  Upgrade notes (read from the same check, shown as plain text), **Back up now** with when the last backup was taken,
  and how to update the way this server runs (all the ways where it can't tell); after an update, an admin's next
  page says **Updated to** the new version once, with a link to its notes (#1597).
- Charts: each section of the lab list (Comprehensive metabolic panel, CBC with differential, Vitals, …) has a checkbox of
  its own, "<section>, all", that charts every lab it shows and clears them again; it reads mixed when only some are
  charted, and the charts are drawn once (#1696).

### Fixed
- Sources → Phone and watch: the QR codes of the upload address and the secret, which Life Dashboard's scanner didn't
  take and a phone's camera opened in the browser, are replaced by one pairing code, shown with a new secret, that
  Life Dashboard's own scanner reads for both.
- Sources → Phone and watch: the live check for an upload now runs every 5 seconds whenever the setup steps are open,
  even for a secret that has already sent something, and every 30 seconds with them closed (#1620).
- Sources → Phone and watch: when the app's watch folder isn't the one the receiver writes to, so uploads were taken
  but the card stayed on "Waiting for the first upload" or an old time, it now says the receiver got an upload the
  app can't see, when, and to check that the app and the receiver use the same `WATCH_DIR`. The receiver's status file
  that says so (`receiver-status.json`, beside its keys) is sealed with the app's key like every other file it writes
  (#1619).
- Two-factor sign-in: an authenticator code typed in full-width or Arabic-Indic digits (such as `１２３４５６` or
  `١٢٣٤٥٦`) is read as its ASCII digits at sign-in, the fresh check, turning two-factor on and replacing recovery codes
  instead of answering 500 and counting as a wrong code; non-ASCII non-digits are refused cleanly (#1562).
- Requests now read only the session cookie for how they arrived (`__Host-sg_session` over HTTPS, `sg_session` over
  plain HTTP), so an HTTPS request rejects a plain `sg_session` cookie and an ended `__Host-` cookie no longer hides a
  live `sg_session` over plain HTTP; signing in over HTTPS also ends any replaced plain-HTTP session row (switching
  between HTTP and HTTPS or changing `COOKIE_SECURE` requires signing in again) (#1560).
- Built-in HTTPS: an `X-Forwarded-Host`, `-Proto` or `-For` a client sends straight to the HTTPS port is dropped
  before the app sees it, so it no longer passes the cross-site check for another site's page or changes the addresses
  the app gives out (#1518).
- Built-in HTTPS: every answer, the host check's and cross-site check's refusals and addresses with nothing there
  included, now carries nginx's security headers (`no-store`, `nosniff`, `X-Frame-Options`, the content security
  policy, referrer and robots rules), keeping any an answer sets itself (#1587).
- A request sent to a name that isn't one of this server's is refused without naming its public address, and the
  sign-in page says the sign-in provider is off without naming the provider's host (#1592).
- Built-in HTTPS now starts listening only once the app's start-up (database upgrade, keys, re-encryption after a key
  rotation) is done, as nothing reaches the app behind nginx before then; it used to answer during it, signed-in
  requests reaching a database mid-upgrade and sign-ins answering 500 (#1576).
- Built-in HTTPS now closes a connection whose request headers haven't all arrived within 60 seconds and caps its
  connections at 1024 (one past that is closed at once, without an answer), as nginx does; a client could hold connections open with unfinished
  headers until the server ran out of file descriptors and nobody could sign in (#1519).
- An admin without a second factor on a multi-account server now gets a member's view of Outside connections, profile
  settings, lab name matches, update checks, connected sources' admin flag, and profile creation until they set up a
  second factor (#1542).
- Accounts: removing any account for good (not only when handing profiles over), taking an admin's role away, and
  enabling a disabled account now require a fresh identity check (#1564).
- Accounts: two admins demoting, disabling or removing each other at the same moment can no longer both succeed and
  leave the install without an active admin; account edits now run atomically in one transaction (#1565).
- Open sign-in routes, first-run setup (`profile_name`) and passkey rename no longer answer 500 on lone UTF-16
  surrogates (such as `\ud800`, now refused with 4xx and still counted by the sign-in throttle) or on malformed passkey
  answers whose `response` isn't an object (now refused as a stale passkey); `POST /api/login/passkey/options` is now
  throttled per account (with a ticket), known browser, or address group (an IPv6 `/64`), and pending passkey
  challenges are capped per account or address group so a flood from one address group can't evict other people's
  prompts (#1569).
- At the Trace log level, query field names are written escaped, so a field name holding a line break can no longer
  add a line of its own to the log (#1578).
- Sign in with OIDC: after **Log out** in a browser, its next **Sign in with** the provider asks the provider to sign
  its person in again (`prompt=login`), so on a shared browser the next person no longer lands
  in the last person's account; the sign-in page and README say that logging out of Sanguity doesn't log out of the
  provider (#1526).
- Sign in with OIDC: while the provider is down or its discovery document is wrong, a failed discovery is remembered
  for 30 seconds and sign-in starts answer 502 from it, without contacting the provider or adding an Outside connections
  row each time, and starts arriving while it's being asked wait for that answer; **Test connection** still asks
  (#1551).
- Changing your password, using **Sign out all other devices**, or removing a passkey now also forgets every other
  known browser for your account (while keeping this browser and leaving other accounts on a shared browser untouched)
  and cancels any in-flight two-factor sign-in tickets, as do admin resets, disables, and recovery-code sign-ins (#1566).
- Turning on your first second factor (the authenticator app with no passkey, or a first passkey with the app off) now
  signs out your other devices, forgets their known browsers and cancels in-flight sign-in tickets (keeping calendar
  feeds and the notification topic), so a session someone opened with your password alone doesn't outlast it, and a
  sign-in whose password was being checked at that moment asks for the second step; the page says how many devices
  were signed out (#1568).
- Settings → Install → Accounts and sign-in: the "Confirm it's you" fresh check now names the pending action (such as
  resetting an account's password) across Settings, and starting another action or switching Settings groups cancels
  and closes any pending check so confirming later can never carry out an earlier action (#1583).
- CI: every action in the workflows is now pinned by its full commit SHA with the version in a comment, as the release
  workflow already was, so a moved tag cannot change what CI runs (#1589).
- The web (nginx) container in `compose.release.yaml` and the CasaOS and TrueNAS templates no longer mounts the whole
  data folder: the app writes the URL base to the data folder's `web/` as it starts, and nginx is given only that
  folder, read-only, so it can no longer read the database, the profiles' files or anything else kept there. Every
  service in the compose files and templates now also drops all Linux capabilities and can't gain new ones
  (`no-new-privileges`); only setup, which runs as root, keeps `CHOWN`, `DAC_OVERRIDE` and `FOWNER` (#1548).
- The anonymiser (`tools/anonymise.py`) reads a `.txt` as a table only when its lines have a consistent column count and
  short cells (and, with commas, a header of three or more columns), so a short letter whose lines have commas becomes "Text removed."
  instead of being kept, signature and all (#1528).
- The anonymiser (`tools/anonymise.py`) uses a FHIR attachment's `contentType` only when it is a string, so an object
  there no longer ends the run in a traceback with no copy (#1530).
- The anonymiser's `--jitter` now also moves the measurements in a C-CDA's narrative table ("11.2 g/dL", "148/92 mmHg"),
  to the same value as the entry's, instead of leaving the real ones; and Settings → Install → Logging's Log level
  help no longer says no name is ever logged, as the security lines name the account's username (#1594).
- Cycle tracking: an uploaded Apple Health export whose rewrite without its cycle records needed more time or memory
  than the server allows (or whose reader the system stopped) is no longer kept with them unsaid: an upload's finish
  refuses it and doesn't keep the upload, turning tracking off or deleting its data says the deletion isn't done yet,
  and the next three starts try it again without holding up the uploads after it, then say so once and leave it
  (#1545).
- Cycle tracking: turning it off or deleting its data now also takes the cycle records out of the profile's data a
  restore set aside (`before-restore-<time>/`, kept 30 days; only where it's the same profile, and a deletion whose
  set-aside database can't be read stays not done), and its import jobs no longer count them; Sources → What
  deleting reaches names the phone and watch data a restore set aside as not reached (#1591).
- Sign in with OIDC: a saved client secret this install's keys can't open (after a key was removed) is treated as none
  saved, said once in the log, so a provider sign-in ends in the provider's plain refusal instead of a 500, and an
  issuer with an unclosed `[` bracket gets the field's own message instead of a 500 (#1529).
- The outbound proxy's password from the environment (`OUTBOUND_PROXY_PASSWORD`) now goes only to the proxy it was
  first sent to, and the sign-in provider's client secret follows its issuer's origin (scheme, host and port): a saved
  one is removed when the issuer moves to another origin, and the environment's `OIDC_CLIENT_SECRET` goes only to the
  issuer it was first sent to, so an admin who points either elsewhere no longer receives the secret, even after the
  environment's value changes; the page says when it isn't sent, and `python -m server.manage secrets-rebind` binds
  both again to the ones in force (#1553).
- Settings → Install → Accounts: an account's menu now lists every linked sign-in, including one linked at an earlier
  sign-in provider (marked "earlier provider"), each with Unlink, so an identity that would sign in again if that
  provider were set back can be seen and removed (#1588).
- Cycle tracking: turning it on or off and deleting its records are logged in the profile's activity as a setting
  changed, with the kind sealed in the detail; entries an older version logged as "cycle" are re-labelled, so nothing in
  the database or its backups says a profile tracked its cycle once its deletion is done, and the database zeroes the
  space it frees (#1546).
- Watch receiver: its log lines for a cycle records' deletion, and for an upload it skipped or a failure there, no
  longer name the profile or how many archived uploads were rewritten; it says nothing when nothing was, and words the
  first check of a profile's archive as a check (#1543).
- Journal and insurance photos: a JPEG's JFIF thumbnail and any JFXX block, which can hold the picture as it was
  before a crop, are now taken out (the JFIF header kept with a 0 x 0 thumbnail), and the reply says other details
  were removed (#1559).
- Imports and connected sources: the decrypted copy of an upload, an unpacked zip, a source's records or a command-line
  Apple Health export that a hard stop (out of memory, a power cut) left in the temporary folder is now removed at the
  next start, before jobs and syncs start; only the app's own user's folders, never through a symbolic link, and never
  one another process is still reading (#1537).
- Import history: undoing an export loaded with `server.manage import` now also removes the uploads that export put
  back (the original portal files holding its records), from disk and from later exports, except one an import job is
  reading, another import was saved from, or a saved record's document is stored in (#1533).
- Find your provider and Medications: a provider search and the directory entry opened are kept in the page's own
  history entry, and Its claims on Costs links to Costs' claims without the drug's name (a new tab opened from it is
  handed the drug once, in this browser, and that's cleared at sign-out), so neither stays in the browser's history or
  address suggestions after Log out (#1524).
- Share links: a shared page takes the link's token out of its address once read, so a printed page's header or footer
  no longer carries a working link; a reload still shows the records, and the page's address alone says to open the
  link again (#1555).
- Share links: the shared page no longer registers the app's service worker in a visitor's browser; in a browser
  Sanguity isn't otherwise used in, it removes one an earlier version registered there, with its copy of the app
  (#1590).
- Outside connections: clearing the history of outside contacts now says beforehand that each profile's own activity
  loses its entries of them, which its owners and editors read, and leaves each such profile one entry saying who
  cleared how many of its (listed under its log's Outside connections filter too), so its owners can still see it
  happened (#1556).
- Sharing: removing someone from a profile, or disabling their account, now also ends their notifications for it, so
  sharing it with them again or enabling the account doesn't send to their topic before they turn them back on (#1571).
- `manage create-user --admin` now makes the new admin owner of the profiles nobody has access to only when it's the
  install's first account, and then says which in its output and in each profile's activity; a later admin made there
  owns none (#1575).
- Calendar feed: a follow-up's words and who a records request went to now show only in a feed set to full details;
  a minimal feed says "Sanguity follow-up" or "Sanguity records request" even when its person ticked the box, whose
  label now says so (#1570).
- Importing payments: a payee or memo with the word premium alone ("Premium Eyewear Outlet", "premium lens fitting") is
  no longer filed as a health insurance premium and left out of out of pocket; only the category column or "insurance
  premium" does that (#1573).
- Emergency card: the lock-screen image never cuts a section below its first line, so a person's only allergy and
  blood type stay on it; when the sections still don't fit, the image leaves its QR code off first (the page says
  so), then uses smaller type. A blood type cut short says "and N more blood types", not "more lines" (#1580).
- Growth charts: a child's age beside each measurement now counts completed calendar months from the birth date (and,
  corrected, from the due date), so a measurement on the first birthday reads "12 months" and on the second "2 years",
  not a month short (#1525).
- Visit summary: with no lab results since the chosen day, the preview and the PDF now say "No results since <date>."
  (or "No results in the records yet.") first and leave out the empty out-of-range and trends sections, instead of
  saying nothing is outside its reference range, which read like a clean result (#1567).
- Medications: **Put back as listed** on a medication of the records that was stopped, started again and stopped again
  now also takes away the times it was started again, so it is current as the records list it, on the Medications tab
  and the visit summary, and its Undo brings both back; a stop changed to a day after the medication was first started
  again, or to none, is refused with the day to give instead, as are times started again sent back by an Undo that
  begin before the stop or on a medication not stopped (#1531).
- Medications → Today and the Overview: once a dose is logged on an "Any time" row (a medication with no schedule), the
  row offers **Log another dose** alone (**Log a dose** when the only one logged was Skipped), with focus on it, instead
  of Taken, Taken late and Skipped again, which read as if the tap hadn't registered, so a second tap logged a second
  dose (#1547).
- A follow-up or medication saved on a profile whose records weren't shown yet now keeps its form busy until they are
  drawn, so a second press of Save while they were no longer saves it twice (#1584).
- Import: a lab draw already here ticked to add anyway under **Already here** is now saved with its text results
  (such as a urine colour) and those its source changed since, each with its row; only its unchanged numbers were
  added, leaving the other rows with no result of their own. A result its source changed is then added as a second
  copy rather than updating the one here, so both are kept and charted, as with any draw added anyway (#1534).
- Start-up merging of a connected source's doubled lab results (#1082) no longer removes the row of the result it keeps
  when two copies of it sit in that row, which left that result with no row and its lab event gone (#1516).
- Lab name matches: after loading an Export everything file (from the command line or uploaded on the import page), a
  match covers the loaded results it filed, so its count is right and **Change** and **Keep as its own test** move
  them; each loaded lab keeps the importer it first came from, and an export of that profile keeps it again (#1549).
- Lab results imported before 0.2.0 now keep whether their one-sided range leaves its limit out, as imports have since
  then (#780): at the first start of this version, each such result whose lab event printed the range ("<5", ">60")
  gets it from there, so a value exactly at the limit (5 against "<5") is flagged High; the app's log says how many
  (#812).
- A medication's schedule now runs from the medication's start: one added with a start after today no longer gives
  dose notifications, calendar feed events or missed doses in the counts before it starts, and Add a
  schedule's From starts at its start instead of today (#1412).
- Dose notifications: two schedule lines at the same clock time in two time zones (08:00 New York and 08:00 Los
  Angeles) now each get their dose notified; only the first was. A dose notified in the minutes before upgrading isn't
  notified again after it (#1572).
- A dose logged without its scheduled time (from the phone, or typed in the medication's drawer) now goes to a
  scheduled dose within two hours on either side of midnight: the nearest whose time had come, unless one still to
  come is within 30 minutes and nearer, or none has come. A 23:30 dose taken at 00:10, or a 00:30 dose taken at 23:50
  the evening before, counts as taken in the week's counts, the visit summary and Today's doses instead of as missed
  and as another dose; with doses at 22:30 and 00:30 one taken at 23:50 is the 22:30's, and with 09:00 and 11:00 one
  taken at 10:50 is the 11:00's. Today says a dose from the evening before was yesterday's ("Taken · yesterday 11:50
  PM"), and lists a dose logged today for yesterday's or tomorrow's time under Also, saying which; a viewer's Today now
  shows a row filled by last evening's dose instead of "Nothing logged today." (#1581).
- Notifications: a recovery-code sign-in and turning off your own two-factor sign-in now say that your notification
  topic is new, as a password change already did, and every topic made new along with another change (a password
  change or an admin's password or two-factor reset, a recovery-code sign-in, signing out other devices, a passkey
  removed, another notification server), rather than by **Make a new topic**, marks Settings → Notifications with "Your notification topic is new: subscribe to it again" until its address is copied
  or a test reaches it, so dose reminders no longer stop silently while the ntfy app stays on the old topic (#1558).
- Labs: a result in another unit than its test's first series (the first with results), where the app knows the exact
  conversion (such as 131 g/L of hemoglobin typed in beside results in g/dL, or glucose in mmol/L beside mg/dL), now
  joins that series instead of starting a second trend of the same test: on Labs, Trends, the Overview and Settings'
  preview of its tiles, in the visit summary, share links and the lab-day PDF, shown in that series' unit (or the units
  you chose), with the value as reported beside it. It is stored as reported. A unit with no known exact conversion, a
  result with another LOINC code than that series' (a urine creatinine beside a serum one), and a second unit within
  one upload or one save still start their own series (#1540).
- C-CDA and FHIR imports: a result with no value of its own whose interpretation is HL7's POS (positive) or DET
  (detected) now keeps it as the result's text, "Positive" or "Detected", instead of dropping it; it sets no abnormal
  flag, which only the report's own H, L or A flag does (#842). An older C-CDA uploaded again whose panel had such a
  result with no value may show that panel a second time, as the result's text is part of how the panel is recognised.
- Sources → Phone and watch: Android's Life Dashboard step now links Google Play (listed as Health Data for Home Assistant,
  a one-time fee) as well as F-Droid, Play first (#1654).
- Settings: a number that isn't a finite number (NaN or Infinity) sent to a whole-number setting, a profile's or the
  install's, is refused with the usual sentence instead of failing with a server error (#1579).
- An id too large for the database (a path, query or body id of 30 digits) now answers Not found instead of a server
  error (#1478).
- Emergency card: control characters, lone surrogates and bidirectional controls are dropped from its text, which a
  lone surrogate made fail with a server error; any other text saved with a lone surrogate (a journal entry) is
  refused with "The text has a character that can't be saved." instead of a server error (#1561).
- Outbound proxy: a notification server on 100.64.0.0/10 (Tailscale, carrier-grade NAT), which may use http:// as a
  local one, is now reached directly like the other local addresses, instead of through the proxy with its token
  unencrypted (#1554).
- Outbound proxy: its help and the README now say that Health Links are the exception to the proxy looking up names:
  the server looks up a link's host itself, to check it's a public address, then connects to that address through the
  proxy (#1552).
- Health Links: a link's server that sends its answer a byte at a time is now cut off after four times the wait for
  a Health Link's server (`SHL_TIMEOUT`) for one request, redirects included, and eight times it for the whole link
  (its manifest and every file), with "took too long to send it", instead of holding one of the server's workers for
  as long as it keeps sending (#1550).
- Restore: a restore that keeps today's access now also keeps the activity log's entries made since the backup (an
  account's, and those of the profiles the backup has), each with who did it, so a viewer removed or a link revoked
  since keeps its record; and every restore, disaster recovery included, now logs itself in Install activity as
  "restored the backup <name>" by the command line (#1522).
- Restore: a stop (Ctrl-C) just before today's files are moved aside no longer leaves a `before-restore-<time>/`
  folder holding the backup's database, nor the receiver's data staged; the restore is stopped and nothing is left
  (#1089).
- Uploads: finishing a zip with too little room in the app's temporary folder for its decrypted copy (in the TrueNAS
  app, a big Apple Health export) now answers 507 saying how much room it needs and how to give it more, as reading an
  upload does, instead of a bare 500; a temporary or data folder that fills up while it unpacks answers 507 too, saying
  which. The upload stays as it was, to finish again or discard (#1536).
- The key file's new key, uploaded and other encrypted files, backups and the Docker setup's secrets are now flushed to
  disk before they're renamed into place, so a power cut seconds after one is written no longer leaves an empty upload,
  photo, key file or newest backup behind (#1523).
- Rotating the key, and starting with a `sources.json` whose records haven't changed, no longer makes the app load
  the setup build again: re-encrypting a build file keeps its times, and setup keeps its built `data.json`,
  `settings.json` and `corrections.json` when what they hold is the same, so the build's records keep their ids.
  A real rebuild now keeps the name given to the build's import and a records request's link to it (#1544).
- The all-in-one container (`docker run`, the Unraid template) now stops before writing anything when `/data` or
  `/run/secrets/sanguity` isn't mounted, saying what to mount (`-v <folder>:/data`), since the records or the key would
  otherwise stay in the container and go with it at the next update; an unmounted `/backups` or `/watch` is warned about
  in its log. The image also has a health check of the app, nginx and the watch receiver, and the all-in-one container
  allows PGID 0 with another user, as setup does (#1539).
- `server.manage` run as root (as `docker exec` and `docker run` run it on the all-in-one container, which starts as
  root) now runs as the data folder's owner, saying so, so a restore, backup or import no longer leaves files only
  root can open, which the app couldn't read (with the folder root's own or not there yet it stays root and says so);
  the README and the Unraid notes give the all-in-one's whole restore command, after a first start on a new machine
  (#1538).
- Phone receiver: an upload that fails part-way (such as a sleep record without its end time) now leaves nothing
  behind, so the readings before the bad record aren't kept, and reading it again at each restart no longer shifts
  that hour's heart rate average further each time (#1577).
- Phone receiver: a profile whose phone and watch database can't be read no longer stops the receiver for every
  profile: it is set aside beside it as `watch.db.unreadable-<time>`, logged, and built again from that profile's
  archived uploads, and the other profiles start as they were. A first start with the demo data no longer writes an
  empty summary over the demo's phone and watch readings (#596).
- A save from a page opened before someone else changed the same item no longer puts back what that page showed:
  changing a follow-up, a records request, a family history entry of your own, a medication's schedule line, a
  medication of your own or your change to one from the records, an insurance plan or a bill is refused with "Someone
  changed this since you opened it", and **Load it again** opens it as it's saved now to make the change on; a
  medication's **Put back as listed** and its **Undo** are refused the same way, said in a notification; a follow-up's
  **Mark done** changes only whether it's done; and Settings saved as they're picked (Home readings, Measures ticked,
  Units) are refused when changed elsewhere since, and shown as they are now (#1563).
- C-CDA and CareSpace: a health summary declaring a DOCTYPE or entities is now refused by the XML parser itself, in the
  encoding it reads the file in, where a search of the file's bytes missed one in UTF-16 without a byte-order mark and
  its entities were expanded; "<!DOCTYPE" inside a comment no longer refuses a file (#1535).
- Text recognition: a TIFF's size is now read as Tesseract's libraries read it (the first of a repeated width or
  height, SHORT or LONG values only) and a GIF's from every frame, all of them together (each the larger of its screen
  and its image, a GIF whose frames can't all be walked not read), so a picture can no longer pass the size check with
  one size and be decoded at another; a TIFF directory of more than 1,000 entries is refused, and a TIFF of more than 20 pages says
  "more than 20" instead of counting them all (#1477).
- Lab names: the trailing ":" or " -" a lab name the list doesn't know loses is now cut without a regular expression,
  and a name over 200 characters is shown with its spacing tidied only, so a long imported name can't make tidying
  slow (code scanning #57) (#1622).
- Importing: a time in year 1 or 9999 (which, with a time zone, can fall past the calendar's edge) now reads as no
  time, so a FHIR ECG or an Apple Health record dated so is left out (Apple Health counts it among the dates it
  couldn't read) instead of the whole import failing, and a lab result dated so is never matched as the same time as
  another source's (#1486).
- Emergency card: a card at the editor's limits (40 lines of 300 characters in every section, long words with no space) now makes its
  wallet and page PDFs in a second or two, not minutes; the PDFs are the same as before (#1557).
- The browser install step in CI tries its package and browser downloads up to three times, and the upgrade and smoke checks wait for the app and the watch receiver to answer after a restart and send a read again, so one dropped connection no longer fails a run (#1645).
- Sign in with OIDC: a browser's sign-ins with the provider now ask the provider to sign its person in again
  (`prompt=login`) after a session that expired, was signed out for being idle or was ended elsewhere, not only after
  **Log out**: every session started while a provider is set up marks its browser, so on a shared browser the next
  person no longer lands in the last person's account (#1641).
- Settings → You → Sign-in provider now lists every sign-in linked to one's account, one linked at an earlier provider
  marked as such (it would sign in again were that provider set back), each with Unlink; with no provider set up, the
  card still shows those left, to unlink (#1642).
- On Costs, Summary, a large amount (six figures) no longer runs out of its tile and the card when the four tiles sit a row: where a figure is wider than its quarter the tiles go two a row, and one a row where two don't fit (#1692).
- **Labs**: "ALT (SGPT)" and "AST (SGOT)" from a metabolic panel are no longer listed apart from the ALT and AST another
  source gave: SGPT, SGOT and the tests' full names are ALT's and AST's in Sanguity's list of tests, so they're one ALT
  and one AST, results saved before included (unless you kept one as its own test), with no new upload; a test is listed
  under the panel most of its results came in rather than Other, a panel spelled two ways is listed once, and a name
  that ends with its unit ("Band neutrophils (%)") no longer has it added again (#1695).
- Key labs, Labs' Latest and a share link's table now tell a screen reader whether each result is within, above or
  below its range (or flagged on its report, or has no range) and its trend in the period; the strip and the sparkline
  were drawn only (#1532).
- Labs' Latest results now show the date a result was taken under its value, not under the change, where it read as the
  change's date; the Change column says what it is measured from ("since Aug 12, 2026"), and a screen reader reads each
  row's value, unit and date together (#1694).
- Find your provider: Set up (for an admin) opens Settings → Connected sources with the provider handed over in this
  browser once, not in the page's address, so neither the provider's name nor its FHIR base stays in the browser's
  history or address suggestions after Log out (#1644).
- Sources: a link's `?problem=` no longer shows its words in a warning card as if the app said them, and the
  unused `GET` way of starting a connected source's sign-in that sent it there is gone (#1485).
- Export everything and the tax-year report: on an HTTPS install, a request the browser makes for a picture, a frame
  or a style, as an imported HTML record could, is refused and no longer logs an export in the activity of whoever
  opened the record (#1484).
- Demo profile: only the people it's shared with see its name on Settings → Install → General, and only its owner
  can remove it, as for any profile; an admin it isn't shared with is told there's one, and nothing of it (#1474).
- Phone receiver: two blood pressure or temperature readings on one day so large that their average is past the
  largest number no longer put Infinity in the profile's phone and watch summary, which the page couldn't read, so it
  showed none of that profile's phone and watch data; that day's average is left out (#1479).
- Phone receiver: a workout sent by both Life Dashboard and Health Auto Export is now found by its time among the
  few that could overlap it, instead of by comparing every pair, so thousands of workouts no longer hold up every
  profile's uploads for seconds to hours after each upload (#1480).
- Phone receiver: an upload it already has (sent again by the phone, or replayed by someone who captured it) is
  answered as taken without being archived or queued again, and while uploads keep coming the profiles' summaries,
  cycle record deletions and deleted profiles' data are seen to at least once a minute, not only after 5 quiet
  seconds (#1481).
- Phone receiver: at most four uploads whose secret is right are read and parsed at once, two of them one
  profile's (more are answered 503, saying so), one with a bearer secret is cut off when it comes in too slowly as an unchecked one is, uploads waiting
  to be folded in are read back from their archived copy instead of held in memory, and Health Auto Export's time
  offsets are remembered only in ASCII digits, so a profile's phone, or someone with its secret, can no longer make
  the receiver run out of memory (#1482).
- Phone receiver: a deleted reading's id is matched as it is, so a deletion whose id is `%` or `_` no longer deletes
  every heart rate reading of the profile, and one in other capitals no longer deletes another reading's series (#1483).
- Phone receiver: a reading, sleep, workout, glucose or cycle record whose time is in year 1 or 9999 (which its time
  zone can carry past the calendar's end) is left out, counted in one log line, instead of failing the whole upload
  (#1486).
- Visits counted as workouts: the server now matches the workout rules and the page only asks it which visits count,
  so the same engine that checks a regular expression runs it and a rule can no longer freeze Body and activity. The
  matching has a time limit: a rule that takes too long is left out, and the Steps and workouts card names it (#1468).
- Built-in HTTPS now closes a connection whose request body stops arriving for 60 seconds, as nginx does, and closes
  a connection past its 1024 at once, without an answer, instead of holding it for a 503 without the app's headers; a
  client could hold connections open by sending headers and then never finishing the body (#1640).
- The Unraid template's container now drops every capability and can't gain one (`--cap-drop ALL`,
  `--security-opt no-new-privileges`), adding back only what its root start-up needs to hand setup's files to
  `PUID:PGID`, run the rest as that user and stop them, as the compose and CasaOS services do (#1643).
- A restore stopped during its key check no longer leaves a copy of the backup's database in the data folder: the app
  removes it when it next starts (#1473).
- CI: the project's firm rules are now tests (`tests/test_firm_rules.py`): no markup built from a string in the pages'
  scripts, XML parsed only by the importers' hardened readers, pickles read only by the sandbox's restricted
  unpickler, and no shell, `eval`, `exec` or YAML in the server; in the tests, a connection the server's code makes
  around `server/net.py` is refused even to a test server; and the tests of Costs' plan years and tax-year report,
  notifications and Sign in with OIDC, which CI never ran, now run there (#1341).
- Labs: a press and drag on the charts' time axis pinned at the foot of the window pans the charts as a drag on a chart
  does, without selecting the axis's dates, which scrolled the page away under the pointer (#1324).
- The records bar beside the sidebar keeps room for the date boxes on the presets' row, folding as many **Since** buttons
  into **More…** as that takes, so dragging an edge of the overview strip to custom dates no longer moves the strip
  40 px down under the pointer, from about 1100 px wide up at the usual text size; in narrower windows and with larger
  text the date boxes still take a row of their own and can move it (#1323).
- The command palette opened on a page other than the records before that page had loaded who's signed in now
  searches the records once it has: a lab typed there waited on "Looking through the records…" for good, and
  Enter opened nothing (#1723).
- Uploading a file named .zip that isn't a zip (or is damaged) now says so: "isn't a zip file, or it's damaged: it can't be unpacked", instead of "didn't recognise these files" (#1503).
- Your menu now shows the version this server runs to everyone signed in, not only an admin, with **Copy details for a bug report** (the version, browser, system, screen, light or dark and text size, copied and sent nowhere); a checkout names its last release with `-dev` and the commit where the server can read the checkout's CHANGELOG.md and `.git` (a compose checkout install's app container can't, and says "a checkout"; outside Docker, in a git worktree, the commit is left out), and `python -m server.manage version` prints the same. The menu button's name no longer reads "alex , your menu" (#1405).
- Settings → You → Password: Change password with a field empty (or the new passwords unlike) now says which, on that
  field, marked invalid and given focus (#1510).
- Settings → You's password boxes, and the share-link form's name box, From and To, each have one accessible name that
  starts with what is seen (each password box says what it is for); a section's checkbox is named by its title and
  described by what it shows (#1500).
- Settings → You → Two-factor sign-in: step 2 is announced and the code field described by the steps, the recovery codes
  are a list named Recovery codes, and turning it on is announced once done (#1593, #1424).
- Settings → Install → Backups: **Back up now** (and Check, and the update notice's **Back up now**) stays focused while a backup runs,
  and pressing it again then starts nothing; the result line says how it went as before (#1582).
- Labs: **Same result**, **Not the same** and **Undo link** say which result they are about; after deciding, focus goes to the
  new link's line (or the drawer's heading after Not the same), and "Linked: shown once, with both sources." or "Kept apart." is said (#1541).
- Screen readers: Find in Settings says how many parts match once the typing settles, a new receiver secret is announced, and Costs'
  plan year and bill forms mark the field a refusal is about (the date of service, the plan year's start) and say to choose the date (#1593).
- Signing in now goes back to the page that was asked for (such as a profile's Sharing page opened while signed out)
  instead of the records page; only a page of the app, in the same tab, for the same account, and never after Log out
  or a sign-in that ended (#1501).
- Two minutes before a sign-in ends, the page now says so: with idle sign-out on, **Stay signed in** keeps it going;
  at the sign-in's own end (12 hours, or 30 days with a second factor) it says the time it ends and that what's written
  and not saved is kept, to save after signing in again in a new tab (#1593).
- A records page whose sign-in ends with something written and not saved in the drawer (a journal entry being typed)
  now puts the drawer out of sight at once as it asks to sign in again; the drawer, its text readable, stayed in sight
  for the 200 ms of its slide out (#1202).
- Offline records: a records page closed or put away just after it loaded, while its copy was still being kept (the
  insurance cards' photos being fetched), no longer leaves the copy without the profile's settings and watch data, so
  the page opened offline after it keeps your theme, lab names and saved Trends views; until the new answers arrive the
  copy keeps those it had, only for the same account, and none once the server doesn't answer with them (#416, #424).
- With text at 200% on a phone 188 px wide, the sign-in page, setup and an upload's review no longer scroll sideways (a long
  word or date breaks where it has to), and the review's counts of new, already here and possibly the same records, and the
  few records each kind lists, are lists for a screen reader (#1424).
- Layouts that switch where a box is too narrow for its words now switch at a width in rem, so with larger text they switch
  sooner instead of at the same width: the setting rows' and ranges' columns, the lab and medication rows, the claims and
  share tables, the summary's panes and its trends and cards, the import review's tiles, the drawer's title row, the
  emergency card's and the share form's two columns (#1462).
- With text at 200% on a phone the Overview's key labs put each lab's value under its name instead of beside it, so
  names such as Hemoglobin and Potassium are no longer broken in the middle (#732).
- With text at 200%, Labs → Latest keeps a lab's name whole in its column from 900 to 1400 px, stacking its rows a
  little sooner instead of breaking a name such as Lymphocytes in the middle; at the usual size nothing moves (#681).
- With text at 200% on a phone, the step cards of Admin → Connected-source apps and Sources → Phone and watch break
  between words, and in the middle of a word only where it is wider than the card (#807).
- With text at 200% on a phone the Timeline puts each day's date above its rows, and Labs → Latest and Sharing →
  Activity (from 900 px down) stack their rows in one column, and the Overview's Recent activity puts a row's time under its
  title when the card is narrow, so titles and names such as “Inconclusive” and “workouts” are no longer broken in the
  middle of a word (#1458).
- With text at 200%, the sidebar of Settings and the account pages is wide enough for its longest link, so “Connected sources
  (experimental)” is no longer cut off at the edge (#1459).
- A chart's readout that is too wide to sit beside the crosshair (a phone, more so with larger text) now goes under the
  chart, or over it, where it would cover the point it reads (#740).
- With text at 200% on a phone, a time axis's first label no longer sits over the value axis's lowest number (“0h”
  over “2025”) on Body's sleep and activity charts (#804).
- With text at 200% on a phone, Compare's dumbbell rows wrap their words onto more lines instead of cutting them with “…”
  (“↓ 49 poi…”), and its lab and milestone selects take the whole row (#667, #808).
- The printout of a share link with the browser's text at 200% fits the page: tables that ran past a Letter page's edge
  (up to 1470 px wide) wrap their cells instead (#1461).
- Cycle tracking: turning it off or deleting its data now also deletes a phone receiver database that was set aside
  as unreadable, which kept the cycle records until the profile was deleted (#1728).
- Import history: undoing an export loaded with `server.manage import` discards only the uploads that load put back,
  never those an earlier load put back, whose records it had replaced, nor one an install from before kept (#1729).
- Settings → Display → Units: two units picked in a row (weight, then height) and the page left at once no longer lose
  the second on a slow network, where the one sent as the page is left could reach the server before the first and be
  refused as changed since; now whichever arrives first, both are saved (#1730).
- Labs → Heatmap has a row for every lab with a range, however few its results: a lab with under 20 results was left
  out, such as the demo's Magnesium, and a profile with few draws, one from a FHIR export, said “No lab draws in this
  date range” (#1731).
- Settings → Install → General no longer shows a stray “null” under Check for new versions when no newer release is
  known, which a screen reader read out too (#1732).
- Your menu's Copy details for a bug report works over plain HTTP, where the browser keeps the clipboard from the page:
  the details show selected in a field to copy with Ctrl+C or ⌘C. It did nothing there, and said it had selected them
  (#1733).
- Labs' Legend has its gap between each shape and its word again in the Journal and Cycle tracking keys, which read
  “▬note ★symptom” since 0.3.0 (#1734).

### Security

- Turning off the sign-in provider, or every outside connection, while Sign in with OIDC only is on now warns that
  nobody can sign in at all, admins included, passkeys too, and names the commands that put it back; it used to say a
  passkey would still sign in (#1711).
- The phone receiver now refuses every upload while it can't read its secrets file and has none from before, and says
  so in its log, instead of taking the old shared secret from before per-profile secrets (#1712).
- If `server-settings.json` can't be read, the server now keeps the settings it has, refuses changes and Restart now
  until the file can be read, and won't start without a good copy, saying why, instead of dropping the outbound proxy
  and resetting lowered upload limits to the defaults (#1713).
- An `OIDC_ONLY_FILE` that's empty or can't be read, or an `OIDC_ONLY` value Sanguity doesn't take, now keeps Sign in
  with OIDC only on, and an `OIDC_ISSUER_FILE` or `OIDC_CLIENT_ID_FILE` that's empty or can't be read keeps the value
  last read, or, like an issuer or client ID that fails its check, turns the provider off for signing in, saying so;
  before, each counted as unset and let passwords sign in again (#1714).
- Security review: what can be reached without an account (Health Links' servers, the phone receiver, the sign-in
  provider's return, passkeys, passwords and codes, first-run setup, share links, calendar feeds, static files) is now
  ranked by what each parses, with what it can write, its limits and its test; and the settings whose checks read one
  another (Sign in with OIDC only, built-in HTTPS, the URL base, the outbound proxy, trusted proxies, connected
  sources, sign-in lengths, the demo profile) are paired with what happens and the test that holds it, with which
  wins over a default and what a setting that can't be read does (#1343).
- Security review: the features added since 0.2.0 (follow-ups, records requests, family history, key documents,
  Costs' plan years and bills, insurance cards, notifications, text recognition, the emergency card, the journal's
  spots and photos) each have a section of their own saying what input it takes, who can reach it, its limits, what's
  encrypted and the tests that hold it; the sections on uploads, outside connections, Health Links, share links, the
  phone receiver, restores, sign in with OIDC and the containers now cover what changed since 0.3.0, and the review no
  longer says the app runs no commands (it runs Tesseract and its own readers, never a shell) (#1471).
- If the saved settings can't be read and none were read before, the server now makes no outside connections at all
  until they can be, saying so in its log and on Outside connections, instead of letting through hosts an admin
  blocked or connections they turned off with "No outside connections at all" (#1718).
- Blocking the sign-in provider's host under Sign in with OIDC only now asks first, as turning the provider off does,
  warning that nobody can sign in and naming the command that puts the blocked hosts back (#1719).
- A sign-in still being checked as its password was changed (or reset by an admin, or the account disabled), its
  passkey removed or its sign-in provider identity unlinked is now refused, instead of starting a session that outlived
  the change's sign-out of other devices; so is a second step (an authenticator code, a recovery code or a passkey)
  whose password changed after it was typed. A password change, turning two-factor off or starting its setup, from a
  session ended while its password was checked is refused, so it no longer lands over an admin's reset, starts a new
  session or leaves behind an authenticator secret for the owner's own setup to hand out. For a
  password hashed before the pepper, a sign-in no longer writes the old password's hash back over the new one (#1727).
- An Outside connections switch (Health Link fetching, the sign-in provider, notifications, provider directory
  updates) whose saved value can't be read back, saved on or off, is off until it's saved again, instead of falling
  back to on; config show and the page say so, and saving it there works. Any saved server setting that can't be read back is
  named once in the log; a sign-in length that can't be read ends no sign-in, the daily activity clean-up deletes
  nothing while how many days to keep can't be read, and config reset and resetting a section take one away (#1735).

### Upgrade notes
- **With a compose file from 0.3.0 or earlier, or one you keep by hand**: it keeps working as it is, as nginx finds
  the URL base at the same place inside the whole data folder. To give the web container only what it needs, change
  its data mount from `- ${DATA_DIR:-./data}:/data:ro` to `- ${DATA_DIR:-./data}/web:/data/web:ro`, and add
  `cap_drop: [ALL]` and `security_opt: ["no-new-privileges:true"]` to each service, with
  `cap_add: [CHOWN, DAC_OVERRIDE, FOWNER]` on setup (see `compose.release.yaml`) (#1548).
- **PUID 0 (root)** is refused by setup, which says so in its log; PGID 0 still works. Pick a user, set `PUID` and
  `PGID` to it, and `chown -R` the data, backups, watch and auth folders to that user (#1548).
- **The all-in-one container** (`docker run`, Unraid) now stops before writing anything when `/data` or
  `/run/secrets/sanguity` isn't a folder mounted from the machine, saying what to mount (`-v <folder>:/data`) (#1539).
- **Unraid keeps your container's ExtraParams.** Its update doesn't rewrite them, so the template's new
  `--cap-drop ALL`, `--cap-add` and `--security-opt no-new-privileges` flags (`deploy/unraid/sanguity.xml`) reach only
  new installs. To have them on an existing one, copy the template's ExtraParams into the container's settings (#1643).
- **The sign-in provider or the outbound proxy moved to another origin**: the environment's `OIDC_CLIENT_SECRET` or
  `OUTBOUND_PROXY_PASSWORD` isn't sent to the new one, and a client secret saved in the app is removed, until you run
  `python -m server.manage secrets-rebind` (#1553).
- **Older C-CDA files uploaded again**: a panel with a result that has no value of its own and is "Positive" or
  "Detected" may show that panel a second time (#842).
- **Payments files**: a payee or memo that says only "premium" is now filed as medical spending, not a health insurance
  premium. Use a category such as "Health insurance premiums" (or "insurance premium" in the memo), and import the file
  again to re-file earlier rows (#1573).
- **Lab names Sanguity learned**: results saved under "ALT (SGPT)", "AST (SGOT)" or another spelling Sanguity's list of
  tests now knows are shown under their test's name (ALT, AST) where the profile has that test from another source too.
  A name, a range or a key-lab or Labs choice saved under the old spelling is used for the test, unless the test has
  its own; nothing saved is changed. A share link made before this version keeps showing only the results it showed
  (those under the spelling it picked), now by the test's name; a link made since that picks the test shows all of
  it (#1695).
- **A `server-settings.json` the app can't read** (damaged, or owned by another user after a PUID change) now stops
  the server at start-up, with a sentence in its log saying why, instead of it running on the defaults (#1713). Give
  the file back to the app's user (`chown PUID:PGID` on `DATA_DIR/server-settings.json`) or restore it from a backup;
  or start over with the defaults, with `docker compose run --rm app python -m server.manage config reset --all`
  (which also resets the settings saved in the app) or by moving the file aside. Where there's no `docker compose`
  (TrueNAS, Unraid, CasaOS), move the file aside, or on Unraid run `docker exec -u 99:100 Sanguity python3 -m
  server.manage config reset --all` with the container started.
- **`OIDC_ONLY`, `OIDC_ISSUER` and `OIDC_CLIENT_ID` in the environment**: a value Sanguity doesn't take, or a `_FILE`
  that's empty or can't be read, no longer counts as unset: where Sign in with OIDC only was on, it stays on (and an
  unusable `OIDC_ONLY` turns it on), the provider is off for signing in until it's put right, and the log says which
  variable (#1714).

## [0.3.0] - 2026-12-07

### Added
- Settings → Install → General → Phone receiver: **Receiver's trusted proxies** (`RECEIVER_TRUSTED_PROXIES`, a
  restart setting, empty by default). Naming the reverse proxy your phones upload through makes the receiver count
  bad uploads by the address the proxy says it saw, so a stranger's wrong signatures hold up only the stranger; left
  empty, every upload counts by the address it comes from, as before (#1221).
- The getting-started guide offers two-factor sign-in (an authenticator app or a passkey) for your own account, as a
  step you can skip; with it on, a password needs only 8 characters.
- `python -m server.manage lab-names [--profile ID] [--names] [--json]`: each lab name the records hold, with its units,
  LOINC codes, how many results and the test Labs charts it as (and whether Sanguity's list, a lab name match or the name
  itself put it there), then the names that are likely one test, to match in the app or send for Sanguity's list of
  lab names. Names, units and counts only, never a value, a date, a source (one in a name is "(a source)") or a note; profiles by number unless
  --names; read-only, so it's safe while the app runs. Its last part, **Not in Sanguity's list**, lists each charted
  name the list doesn't know and you haven't renamed, most results first, with its unit, its count and the name Labs
  shows it by (tidied, or "-" when that's the name as charted; "-" too where tidying changed a word of a source's name
  in it, so no part of one is printed, and for a name you gave it that only changes its letter case or punctuation,
  never printed; Sanguity's name for a name you gave it that reads as Sanguity's): what the list could learn next (#1336).
- A PDF of one day's lab results, from that day's drawer (**PDF of this day's results**): every result of the day with
  its range and flag in words, and a history chart for each lab you tick (the flagged ones ticked at first) or add,
  over 6 months to everything up to that day; the profile's activity log says who made one, for which day (#1258).
- Labs → Latest has a Show choice, kept for your account on every device: Everything, with results new since you last
  looked tagged New; only what's new since you last looked; or the latest draw day, with a link to that day's results.
  What's new is yours alone on each profile (a viewer's too): results that arrived since you last left Latest, by when
  they came, not ones you typed in yourself; undoing an import or restoring a backup makes nothing old new again
  (#1259).

### Changed
- Connected sources (patient portals and health plans over SMART on FHIR, and Find your provider) are hidden while
  they're off, as they are on a new install: Settings → Install has no Connected sources group, Outside connections and
  Notifications don't list them, and the README no longer describes them. An install that has them on keeps the group,
  to turn them off. They're turned on from the command line, `python -m server.manage config set CONNECTED_SOURCES 1`
  (docs/connected-sources.md) (#1442).
- iPhone: Life Dashboard for iPhone (on the App Store as Health Data for Home Assistant, US$5.99 once) is now the
  phone app on iPhone as on Android, set up the same way: the upload address and the secret, no subscription and no
  header to type. Its HRV is Apple's SDNN, on the HRV (SDNN) line. Health Auto Export stays, folded under the iPhone's
  steps, for ECG recordings, irregular rhythm notifications and medication doses; setups from before keep working,
  and where both apps send a day's reading, Life Dashboard's is used.
- The shortest password is now 12 characters (was 15) while a password is an account's only factor, the minimum
  OWASP ASVS and Login.gov ask for; still 8 with two-factor sign-in on. An admin can raise it under Settings → Install →
  Accounts and sign-in → Sign-in rules (it can no longer go below 12). An install that set its own minimum keeps it;
  passwords already set keep working.
- The shell: on a screen 1100 px or wider the bar is a sidebar down the left, in wine: the profile menu, Search, the
  records' tabs, then Sources, the profile's page and Settings, with Add and your menu at its foot. From 701 to 1099 px
  it is a rail of the same icons, every tab in it and none under More; on a phone it is a row across the top in the
  same wine, the tabs at the screen's foot. Every tab and page opens under one page header, and Settings, Sources and
  the profile's page list their sections beside the sidebar (#1270 to #1277).
- The Overview: a headline that says what the latest draw found and when the next appointment is; a featured trend
  with its milestones, over a period of its own; key labs as one ledger, each value with its place in its range; the
  watch's, the scale's and the home readings as tiles with a trend line each, and a year of steps as a calendar; Up
  next with date badges; today and the record (problems, allergies, immunizations, what's recent, insurance costs)
  beside them on a wide screen, all in one column on a narrower one (#243, #1278, #1279).
- Type and colour: one family, Inter, for everything (Source Serif 4 is left only to the logo tools), cooler
  neutrals and controls in ink. Records are never drawn in the controls' colour: each kind of record keeps its own,
  reference ranges are a light band of their own, a warning has an amber apart from reports and studies, and a mark
  pointed at or selected has one outline (#1263, #1264, #1266, #1267). The kinds without a colour of their own (chart
  activity, letters, medications, claims, the watch's) are one mid grey, a medication's bar and its marks in two
  shades of it, and a second or third series (Compare's second and third labs, Bills paid, a reading at a visit) has an olive and an
  indigo of its own instead of near-black ink (#1265). The new colours' contrast is measured in
  docs/accessibility.md, and a test holds the rules (#1317, #1318).
- The Labs heatmap: a result in its range is the reference ranges' light blue band, as on the charts; out of range is
  red in steps either way, its ▲ or ▼ saying which, and the key is one line. A result with no range to judge it by is
  grey. In Settings, In-range results offers Blue (the default, called Grey before) or Green (#1300).
- Labs, Latest, Compare, the heatmap, the drawer, Settings' lab lists, the command palette, the visit summary, a lab
  day's PDF and share links show many labs by Sanguity's plainer name for them: "Neutrophils (absolute)" for
  "Automated Abs Neutrophil Cnt", "Eosinophils (%)", "Glucose" for "Glucose, Blood", "eGFR (CKD-EPI)". A name you gave
  a lab still wins, and a lab whose Sanguity name would read like another of the profile's tests (letter case, spacing
  and punctuation aside) keeps the name in its records. Only names change: nothing is grouped differently, no match or
  calendar entry changes, and an export keeps each lab's name in the records: Sanguity's names are worked out each
  time the records are read, never stored, and no export (Export everything, FHIR) carries them. Total Bilirubin's
  default name is now "Bilirubin (total)" (#1332).
- Renaming a lab Sanguity has a name for keeps what you pick: **Use the original name** now keeps the name in the
  records (Settings → Names lists the lab with that same name), and **Use Sanguity's name**, or typing it, takes your
  name away; the form says what Sanguity's name is, and each button shows only where it would change the name shown.
  A lab Sanguity has no name for is renamed as before. A profile that took a default lab name off before (Platelet Count
  shown as "Platelet Count") keeps it off: the first start of this version lists each such lab with its own name, once,
  and an export from before does the same as it's loaded. Exports are now marked `sanguity-settings/3` (#1333).
- A lab name Sanguity's list doesn't know is shown tidied where the same places show Sanguity's names: capitals in
  sentence case as panel names already are ("Hepatitis C antibody", "Iron and TIBC"), a trailing ":" or " -" gone,
  ", Auto" gone after "%" or "Absolute", and one last qualifier in brackets ("Blasts (absolute)", "Protein (urine)"
  for "PROTEIN, UA", "Glucose (CSF)"). Brackets at the end (an org, its own brackets too, a unit, "(External)") are
  never changed, a name with brackets anywhere else or unpaired is left as it is, "Abs" is never spelled out, and a
  tidied name that would read like a lab in the list, another of the profile's tests, a visit's vital sign or a watch's
  chart ("HEIGHT" beside a visit's "Height") keeps the name in its records.
  Renaming one to its own name keeps that name (#1334).
- The name in the records is said beside a lab's name only where it helps: a chart's header, its tooltip, a tile, the
  heatmap (on screen, in its tips and for screen readers), Labs' list and Settings' lab lists say it for a name you
  gave the lab in Settings → Names, not for Sanguity's name for it, and never for a name that differs only in letter
  case or punctuation; a Names entry that reads as Sanguity's name (each of the six Names starts with, "Platelets" for
  Platelet Count) is no rename, so a profile that never changed Names says it for none, unless its records also hold a
  lab by that name ("Platelets" beside "Platelet Count"), where the name in the records tells the two apart. The lab's panel, the rename form, the drawer and the command palette
  (when what you typed matched the name in the records) say it for Sanguity's names too. The drawer names each result
  by its chart ("Chloride" for a report's "CHLORIDE"), the report's own name beside it where that reads otherwise, and
  renames it by its chart. The share-link form, Lab name matches and its picker list labs by the names they're shown
  by, in that order; the visit summary's lab suggestions give the name in the records beside; and a share link's page
  says "Named … on its reports" only for the owner's own rename, never for a default name. A name of nothing but a byte-order mark or other
  spacing is no name, on the server as on the page (#1335).
- Sanguity's list of lab names knows more tests, each LOINC code read on loinc.org: blasts, bands, metamyelocytes,
  myelocytes and promyelocytes as counts and percents, NRBC as a count, vitamin D (25-hydroxy), hepatitis B surface
  antigen, hepatitis C antibody, squamous epithelial cells in urine, and sodium and potassium in a random urine; codes
  for immature granulocytes, bands, segmented neutrophils, metamyelocytes and myelocytes as percents; and more common
  spellings ("Lymphocytes, Absolute", "Neutrophils %, Auto", "Bilirubin, Total", "Vitamin D 25-Hydroxy Total"...). New
  imports of these names now group with the listed lab, and in its panel (Blood count, and the new Hepatitis and Urine)
  where the report gives none; results already saved keep their names, and a name you matched or kept as its own test
  stays so (#1338).

### Fixed
- An amount typed on Costs with a comma is no longer multiplied: "12,50" as a bill's amount was saved as $1,250.00; now a comma before groups of three digits is in thousands ("1,250", "12,500.00"), one before one or two digits at the end is a decimal comma ("12,50" is $12.50), a space inside only between groups of three digits ("1 250"); money typed with a comma or space that can't be read ("1,2,3", "12,5000", "1.234,50", ",50", "12 50") is now refused, saying how to write it, for bills, plan years and payments or claims typed in.
- The anonymiser (`tools/anonymise.py`) no longer keeps part of a phone owner's name in an Apple Health device: a name with a comma in it (`name:Robin, Ellis’s iPhone`) is read up to the next field, and a double space inside the name no longer leaves an initial.
- A far date in an imported file (an appointment or result dated 9999-12-31, say), a lab day in year 1, a value near the largest number, or a lab day with odd details no longer makes the calendar feed or the lab-day PDF fail: a date outside the feed or day is left out, and an unconvertible value stays in the unit it was reported in.
- Backups and upgrades: restoring a backup made with another encryption key is refused before anything is replaced,
  even one holding only typed-in records. An older Sanguity started on a database a newer one has migrated stops,
  writing nothing, and says: "This database was written by a newer Sanguity: update, or restore the backup made
  before updating."; restoring a backup holding such a database is refused in the same words (#1215).
- Imports: a number no browser can read (NaN, Infinity, or one too large for any number, written out or in digits)
  no longer gets into a profile's records and stops pages from loading: FHIR, Apple Health, Epic MyChart and claims
  files leave it out (with a warning where they give one), and any other upload holding one is refused in words. A
  C-CDA health summary, or a file in a CareSpace export, larger than 25 MB is refused (200 MB before). Dates typed
  for a records request, a follow-up, a schedule line, a plan year or a bill must be from 1900 to 2200, refused in
  words where a year like 9999 was kept and answered with an error; one already stored loads again, and calendar
  feeds leave out what falls past the calendar's end. An older export of a profile loaded into it again no longer
  adds second copies of entries changed since (#1214, #1217, #1218).
- An Epic MyChart provider comment shows in the lab drawer as what the provider wrote, not as raw data (#1227).
- Records page: a reload, Back to another page, closing the tab or Log out with words typed in the drawer asks first
  instead of dropping them; nothing is asked while a save is on its way or after it. (#1407)
- Picking another profile with words typed in a records drawer asks first, in the app's own dialog; Keep editing keeps the
  words, the profile shown and its menu as they were. (#1407)
- First run, from a first-run app test: the setup code is accepted without its dashes, and setup says where it is
  for the way the server is installed (TrueNAS: its app's Logs) (#1428); a new account's one-time password is four
  groups of four lowercase letters and digits, easy to read aloud, and isn't asked for again when choosing one's own
  password straight after signing in with it (#1430); the getting-started guide's key step says who copies the key, on
  the server (#1431); Phone and watch says what setting it up takes before its steps, explains F-Droid and links the
  README where it pointed to a guide the app hasn't (#1429); an import's review names a medication left out for having
  no start date, with what to do, where the note was collapsed and unnamed (#1432).
- Back from a getting-started step goes to the step before instead of leaving the guide (#1434); two-factor setup
  keeps the key you scanned when the page is reloaded before Confirm (#1435), and a wrong password's message goes once
  the right one is typed (#1433); search finds a result in words only, such as "Color of Urine: Yellow" (#1436); an
  empty zip is said to be empty (#1437).
- The getting-started guide opens by itself once: leaving it by the menu (the Overview, Labs or any tab) no longer
  sends you back to it each time while your profile is empty. It stays under Getting started in your menu.
- Costs: a bill with no claim paid in instalments now shows as paid: payments to its provider in the six months after it
  that add up to it exactly are matched to it (two $150 payments for a $300 bill), never one payment to two bills, and
  never more than the bill. Payments that don't add up to it (one $150 payment so far) aren't matched, and the whole
  bill stays in Not yet paid; if you paid another amount, change the bill's amount (#1355).
- Costs: Payments and bills now counts an unpaid bill as the Summary does: its "Not yet paid" figure (it was "Claim
  shares with no payment") adds the bills with no payment to the claim shares, the bill is listed under Every amount
  paid or owed, and it's in Total out of pocket until it's paid (#1379).
- Emergency card: a line typed in a section's box but not added with Add was dropped on Save the card and Download
  PDF while the page said Saved. It's now put on the card, and the message says so; typing in a box marks the card
  unsaved (#1353).
- Settings: Reset to defaults removed every milestone with one click (and the same for a list whose default is empty,
  like ranges, saved views or visits counted as workouts, or lab names of your own). It now asks first, naming what it
  removes (#1357).
- Share links: a strength typed in for a medication ("10 mg") was left out of the share page; it's shown after the
  name, as the app's drawer shows it, and the link form's Medications line says it's sent (#1358).
- Medications: a start date after today is asked about before it's saved, and a medication that hasn't started yet
  isn't listed in Today's doses; its row under Current says when it starts ("Starts Jan 3, 2027"), not "Since" a day
  before a gap. A start or stop date before 1900, typed or changed, is asked about too (#1359).
- Phone sync: a reading the phone sent as a word, or past the largest number, is left out instead of stopping that
  profile's summary and, at its next start, the receiver (on the all-in-one image, the whole app); a store an older
  version filled with such values starts and is summarised again, and a cycle record deletion shows as done even then.
- Today's doses: **Taken** on a scheduled dose logged the moment of the tap (4:52 PM for an 8:00 AM dose caught up
  later), in the log and the summary. It's now logged at the dose's own time (or the tap's, where that's earlier);
  **Taken late** and **Skipped** keep the tap's time (#1361).
- Closing a panel or a phone's sheet that holds something typed or changed and not saved now asks first (**Keep
  editing** or **Discard**), however it's closed: ✕, Escape, swiping the sheet down, a click beside the panel (which
  kept it open without saying why) and the phone's or the browser's Back; so does opening something else in its place:
  another tab, another record, or an Add form. Leaving the page (a reload, the tab closed) doesn't ask. Back now
  closes only the panel or sheet and stays on the tab, the same for every one (a journal entry's took you to another
  tab, a Follow-up's or a records request's seemed to do nothing) (#771, #792, #794, #1354). A second press of Save
  while the first is on its way no longer saves a journal entry, dose or follow-up twice.
- A name typed in the rename box (✎) is no longer lost to a click elsewhere: Save, Cancel or Escape closes it (#772).
- A new journal entry starts as a Note: it opened as a Symptom rated 5/10, so a symptom saved without touching the
  slider was stored with a rating nobody gave (#1362). Choosing Symptom or Side effect starts the severity as "Not
  rated" until the slider is moved, tapped or clicked (a scroll swipe that starts on it doesn't count), and saving it
  so stores no rating. Log a symptom group does the same for each symptom ticked.
- On Sources, and the other pages with a sidebar, Back to the page's address with no section shows the first section
  (All sources), not the section you came back from (#1384).
- A link naming a profile that doesn't exist or isn't shared with you now says so on the page and offers your profiles
  to pick, instead of quietly opening another profile's records.
- Buttons whose spoken name didn't hold the words they show now start with them, so a person using voice control can
  say what they see (WCAG 2.5.3, Label in Name): a schedule's weekdays are named Mon to Sun, as shown, the whole day
  said after; and a spot's Take off this spot, an insurance plan's Show at the desk, Add a plan…, Not this and Adjust
  corners…, a symptom group's Log it, a height's Add to the history, a hidden tab's Show it and a request's Linked.
- A cell count reported per cubic millimetre ("Tho/cmm", "K/cumm", "10^3/mm3") is charted on Labs with the same test
  reported per µL (10³/µL, K/µL): it was a second series under the same name, so a lab name match from a lab that
  reports in Tho/cmm still left two. 1 mm³ is 1 µL; `lab-names` already called them one unit.
- A lab name you matched or kept as its own test keeps going where you chose after an upgrade's list of lab names
  makes it another spelling of a listed lab, or gives it a LOINC code: imports, pulls and results typed in read that
  name as reported, so your choice is still applied. And a file you uploaded before the list gave one of its tests a
  LOINC code, uploaded again after, is found as already here, not saved twice (#1337).
- A lab result dated after today (a year typed wrong) is questioned: Type records in refuses it as it refuses a home
  reading's, and an import's review says so, so you can cancel and correct the file. One already saved is never the
  Overview's latest draw. The review also says which spreadsheet values aren't a number, kept as text results (#1356).
- An imported date that isn't on the calendar (February 30, month 13) is no longer moved to another day: what only it
  dated is left out and the review says so (FHIR, C-CDA, Epic MyChart, CareSpace and insurer claims files, #1360).
- A spreadsheet's, PDF's or portal's "C-Reactive Protein" (or "C Reactive Protein") is charted as CRP, where a FHIR
  result coded 1988-5 already goes, not as a second series of the same test. Results imported before keep their
  series; match its name to CRP on Labs to join them (#893).
- With SI (or conventional) units chosen, a spreadsheet's "1,250" (commas in thousands) is said as reported with its
  unit ("Reported 1,250 mg/dL"), and "<1,250" keeps its "<" when converted (#892).
- Costs: a payment tagged HSA or FSA with no claim matched reads "Work it out" for its claim, not "No claim", and
  saving it changes the claim only when you changed it, so a claim imported later isn't counted twice (#1410). A bill
  with a file but no date, provider or amount is refused before its file is sent, and a bill the server refuses takes
  its file's import back, so saving again leaves one "Bill: ..." document, not one per Save (#1228). A profile with
  only a bill or a plan year typed in opens on Costs instead of "no records yet" (#1236).
- Labs and share links: results given only in words ("No growth", "Negative") are listed on Latest and in a share
  link's Lab results, each with its test and date, instead of an empty list (#1236).
- Emergency card: beside Download PDF the editor names each line the PDF can't print as typed (letters its fonts
  lack), and the printed card's preview is read to a screen reader as its words (#1220).
- Help texts, messages and the start-up log name today's places in Settings and on the profile's page (#1234).
- Imports: a lab series whose name, unit or reported name isn't text, or whose marks aren't of the shape Sanguity keeps, is refused in words naming the field; one kept before (an imported file's "unlisted" given as a list) no longer breaks the records page, Visit summary, lab-day PDF, share links with Lab results or later imports' review.
- Costs: a claim or payment of more than $1,000,000,000,000 (1e308 in an imported data.json) is read as no amount, also in the rows the page adds up, so their sums no longer make the profile's data unreadable or show "$∞"; one typed in or in a payments or claims spreadsheet is refused as too large, and one in an insurer's claims file is left out with a warning.
- Emergency card and visit summary: a medication you added with a strength shows it ("Lisinopril 10 mg tablet"): the card suggests it with it, so its preview, PDF and lock-screen image show it when added (a card saved before keeps its words), and the visit summary's Current medications, on the page and in the PDF, has it.

### Security
- The emergency card's QR codes follow each section's place: the lock-screen image's holds only the sections on the
  lock screen (it held the whole card, date of birth, medications and insurance member IDs too), the printed card's
  only the printed ones, and the editor says what each leaves out.
- Cycle tracking: with it off, Apple Health's other reproductive records (pregnancy and pregnancy tests,
  contraceptive, progesterone tests, lactation, and the irregular, infrequent or prolonged cycle notices) are no
  longer kept from phone uploads or an uploaded export.xml, and turning tracking off or deleting the data removes
  them too. The names Health Auto Export uses for these are the best known, not yet confirmed with the app, so one it
  names otherwise may still be kept. An upload archived just after tracking was turned off no longer keeps its cycle
  records, and an upload never finished is removed a day on while the app runs, not at the next start (#1239).
- The anonymiser (`tools/anonymise.py`) replaces more names and numbers: names in card, bank and insurer downloads'
  columns (Card Member, Payee, Seen By and the like), a C-CDA's policy holder, agent, health system and member IDs,
  a phone or watch named for its owner in other languages or accented letters ("iPhone de Émilie", "Zebulons
  iPhone"), device serials and Bluetooth addresses, and a name inside a longer word or file name; a column it can't
  classify is named in its report under "Look these over" (#1240).
- The phone receiver reads at most four uploads at once before knowing whose they are, answering more with "Too many
  uploads are being checked at once" (503); a connection silent for 30 seconds is closed, an upload that trickles in
  too slowly is stopped (408), and a signed one cut short counts against its address. Uploads with a right bearer
  secret are never held up. Wrong bearer secrets are answered 429 after ten in 15 minutes. Phone readings or sleep
  stages past the largest number no longer break the Body and activity tab (#1221, #1218).
- Labs: an imported result row with a very long name made of " (" no longer makes every read of the profile take
  seconds to minutes.
- Costs: thousands of payments and bills to one provider on one day no longer make every read of the profile take
  seconds to minutes, and an export with more bills or plan years than a profile keeps (2,000 and 100) is refused,
  saying why, as typing one more in is. An export from a profile that holds more than 2,000 bills (possible only by
  loading exports into it before) can no longer be loaded: remove some bills there and export it again.
- Costs: thousands of payments, claims and bills of one day and provider no longer make every read of the profile
  take seconds or run out of memory, matching payments to claims and bills, bills to claims and payments sent twice.
- Workout rules that could make matching very slow (an optional part inside a counted repeat, or many alternatives
  side by side) are refused when saved, saying why; ordinary rules like `(physical )?therapy` are taken as before
  (#1221).
- A Health Link whose host resolves to an IPv6 address carrying a private IPv4 address is refused before anything
  connects (#1209).
- A document whose file began like a crafted PNM picture header (P1 and " #" repeated) no longer stalls the whole
  server while its text is read: the header's pattern now runs in linear time (CodeQL py/redos).
- Sign-in and second factors: wrong passwords sent all at once are held to the free tries like ones sent one after
  another, at sign-in and wherever a signed-in person is asked for their password. One account guessed at from any
  number of addresses gets no more than 100 wrong passwords checked in any hour, and a flood of made-up usernames
  can't make the app forget them. A browser that signed in to the account before still gets in meanwhile; a new
  browser waits until the guessing has stopped for an hour, so someone who keeps it up keeps new browsers out for as
  long as they do (restarting the app clears the counts). The same authenticator code sent twice at once is used
  once, and pressing Confirm twice when turning on the authenticator app leaves it on. Remove demo asks the admin to
  confirm it's them first, and a passkey refused while confirming it's you says why where it was asked (#1213, #1208,
  #1224).
- After an admin's Reset password, the account's passkey or sign-in provider no longer lets someone choose its new
  password without the one-time password, nor anyone once it has expired; an account held only for a short password
  now always types its current password to change it; and a wrong password takes no longer to
  refuse for an account with a one-time password waiting than for any other, so it doesn't tell which are (#1430).

### Upgrade notes
- **Take a backup first, and keep it.** Going back to 0.2.x after upgrading isn't supported: restore that backup
  instead: 0.2.x doesn't check which version wrote the database it starts on.
- **The first start can take a few minutes** with large Apple Health exports: it reads each again to take out the
  reproductive records above where cycle tracking is off. If the app is stopped meanwhile, it carries on at the next
  start. If you changed a restart setting just before upgrading and the first start takes longer than 180 seconds,
  that setting goes back to its previous value once: set it again after the start finishes. The phone receiver
  likewise deletes cycle-tracking data once more for each profile with tracking off.
- **Make your emergency card's lock-screen image again** if you put the QR code on it: one made before this update
  still holds the whole card's QR code. Emergency card → Lock-screen image → Download image, then replace the old one
  on the phone.
- **Share links made before this update** now also show lab results given only in words ("Negative") and a
  medication's strength, where they were left out.
- **An export from a profile holding more than 2,000 bills** (possible only by loading exports into it before) can no
  longer be loaded: remove some bills there and export it again.
- **An account an admin has reset, or held for a short password,** types its current or one-time password to choose a
  new one, even right after signing in with a passkey or the sign-in provider.

## [0.2.1] - 2026-11-30

The first release: an overview of the app is in [docs/release-notes/0.2.1.md](docs/release-notes/0.2.1.md).

### Added
- `tools/make_samples.py` builds the sample imports pack for testers (sanguity-sample-imports.zip): one zip per
  importer fixture with a README of what each is, what lands and the review's expected notes.

### Fixed
- A profile's page switched to another profile while the first's settings were still on their way no longer draws the
  first's sections under the second's name once they arrive, and the last profile's parts, shown until the new one's
  are drawn, can't be changed or saved meanwhile: a setting changed there was saved to the profile just picked, and
  People's share box and the Emergency card shared or saved the first while under the second's name. A change to the
  Emergency card, an insurance plan, a lab match or People answered after a switch no longer draws the first profile's
  under the second's name, or switches back to it. The calendar feed too: a feed made, or a new address got, answered
  after a switch showed the first profile's private feed address and QR code under the second's name, and the first's
  Turn off, pressed before the second's feed was drawn, turned off the second's. Changes to the Emergency card not saved
  yet are counted by the group's bar, with its Save and Discard, and switching profile or leaving the page asks first:
  they were lost without a word. The visit summary's form, answered late after a switch away and back, is no longer
  drawn over the one shown since, wiping the questions typed there. About this person's Save and the visit summary's
  questions saved, answered after a switch, are said with the profile's name, not under the other's.

### Upgrade notes

From an install made before accounts:
- After updating, `docker compose logs app` shows a setup code; the account you create with it owns your
  existing records. `auth/htpasswd` and `auth/token.conf` are no longer used and can be deleted.
- The ports changed to 8730 and 8731. To keep the old ones, add `WEB_PORT=8080` and `RECEIVER_PORT=8081` to
  `.env`; otherwise update bookmarks, your reverse proxy and the upload address in the phone app, or watch data
  quietly stops arriving.

From an install that keeps records in `data.json` (before #103):
- Nothing to do. On the first start each `DATA_DIR/profiles/<id>/data.json` is loaded into the database
  (schema version 10), then deleted; a `data-before-v10.json` an earlier version kept beside it is deleted too
  (#934). A file that can't be read is left alone with a message in the log, and the app still starts.
- `corrections.json`'s `not_hospital_stays` are moved into the app's corrections once, at the first start.
- Milestones, from `corrections.json` and from the records' `data.json`, are moved into each profile's settings
  once, at the first start (#39). After that `corrections.json` isn't read and can be deleted; `build.py` no
  longer reads it. A `visitWorkouts` rule written before #43 keeps working as the regular expression it was.

From an install that matched lab names at an import's review before #546:
- Open Labs and ranges → Lab name matches once (the command palette finds it), as an admin: a match remembered then
  that today's rule wouldn't make is listed first as "To check" and isn't used until kept (#569): a review's is its
  profile's (#1097), for its owners and editors to keep or forget; one for every profile is under For every profile
  on this server (#1114), for an admin. Results already saved keep their series.

From an install with one watch receiver secret (before #46):
- Nothing to do for the phone that's already set up: `auth/watch_secret` keeps working as the first profile's
  secret until that profile makes its own on Sources → Phone and watch. With your own compose file or install
  template, give the app write access to `WATCH_DIR/keys` (`compose.yaml`, `compose.release.yaml` and the templates
  in `deploy/` mount it), or secrets made there can't reach the receiver.

From an install with connected sources (before #228):
- To offer immunizations, allergies, pharmacy fills and appointments, add their scopes to each source under
  Settings → Install → Connected sources (experimental) → Set up a source (the source says which kinds it leaves out;
  the walk-through lists the scopes) and their types in the app's registration at the vendor. Existing connections
  keep pulling what they did, and ask to sign in again only when someone turns a new kind on.

From an install whose connected sources pulled lab results (before #885):
- Nothing to do: on the first start after updating (schema version 40), the lab results each connection saved take
  their rows' records from what that source has sent (#899), and the log says how many. A connection disconnected
  by then kept nothing to give them from: its records take theirs from a connection to the same portal the profile
  has, or keep none. The lab results of a day a pull reads take theirs then too (#909): those of a connection to the
  same portal connected again, and those of an upload of the portal's own export, each row the one the portal sent.

From an install whose phone already sent blood glucose (before #181):
- Nothing to do: on its first start after updating, the receiver reads the glucose in the uploads it has archived in
  `raw/`, once, and writes the summary again. For a CGM in Health Auto Export, add an automation with blood glucose
  alone and no time grouping (Sources → Phone and watch); readings grouped into hours are left out.

From an install whose phone may have sent cycle records (before #183):
- Nothing to do: on its first start after updating, the receiver rewrites each upload archived in `raw/` without any
  menstrual cycle record, sexual activity or basal body temperature it holds, once, as cycle tracking starts off for
  every profile.

From an install with your own compose file or template (before #227):
- For backups to include the phone and watch data, the app needs the receiver's folder read-only: in `compose.yaml`
  add `- ${WATCH_DIR:-./watch-data}:/srv/watch-store:ro` and `SANGUITY_WATCH_STORE: /srv/watch-store` to the `app`
  service; in `compose.release.yaml` mount `- ${WATCH_DIR:-./watch-data}:/watch:ro` in place of the `/watch/public`
  line. Until then **Settings → Install → Backups** says the backups don't have it. Restoring now stops the receiver
  too (README, Backup and restore).

From an install whose profiles with a phone were deleted (before #588):
- The receiver deletes the phone data they left a week after it first starts with the updated app (#593), and its
  `before-restore-<time>/` folders 30 days after each restore. To keep one longer, copy it out of `WATCH_DIR` first,
  or raise Unclaimed data, kept (Settings → Install → General → Phone receiver) or What a restore replaced, kept
  (Settings → Install → Backups).

From an install that was ever restored from a backup (before #595):
- On its first start after updating, the app deletes each `DATA_DIR/before-restore-<time>/` folder made more than 30
  days ago. To keep one, copy it out of `DATA_DIR` before updating, or raise What a restore replaced, kept (Settings →
  Install → Backups) after.

From an install whose `.env` sets the server's settings (copied from `.env.example` before #999):
- Nothing to do: on the first start, each of the server's settings `.env` still sets is taken into the app once
  (#1158; Install activity and Settings → Install → General say which). From then on it's changed in Settings →
  Install, or with `python -m server.manage config set NAME VALUE`; a change to it in `.env` is ignored, with a warning
  in the app's log naming it, so take those lines out at your leisure (the new `.env.example` has none). The sign-in
  provider's fields, the notification token and the outbound proxy's password may stay in the environment on purpose,
  and then win, shown locked. On TrueNAS and Unraid, the Public Origins and Secure Cookie fields (marked legacy) are
  taken in once the same way, as are values under TrueNAS's Additional Environment Variables.

From 0.2.0-rc.1, the pre-release:
- If `.env` sets `HTTPS_PORT`: take 0.2.1's `compose.release.yaml` and rename that line of `.env` to
  `HTTPS_PUBLISHED_PORT`; if built-in HTTPS couldn't be reached, set the HTTPS port back to 8443 under Settings →
  Install → General → Host (#1222). Nothing else to do: its settings are kept and its database is migrated on the
  first start.

Moving an install from a git checkout to the published image: see [Upgrading to a release](README.md#upgrading-to-a-release).

## [0.2.0] - 2026-11-30

0.2.0 was tagged but never released: its release checks found that switching profiles on a profile's page could show
and save the previous profile's settings, fixed in 0.2.1. 0.2.1 is the first release, and the notes below describe what
it ships. An overview of the app as 0.2.0 was tagged is in [docs/release-notes/0.2.0.md](docs/release-notes/0.2.0.md).

### Added

**Accounts and security (Phase 1)**
- Accounts, profiles and roles behind a backend (FastAPI): each person signs in with their own account, each
  person whose health is tracked has a profile, and a profile is shared as owner, editor or viewer (#1).
- First-run setup in the browser with a one-time setup code from the app's log; the first account is the admin.
- Two-factor sign-in with an authenticator app and recovery codes (#65), and passkeys (#72). Admins need a second
  factor, and the most powerful admin actions ask for a fresh check (#85).
- Session lifetimes that depend on the second factor, and an optional idle timeout (#83).
- Common and breached passwords are refused (#15); password and recovery-code hashes are peppered (#84).
- Encryption at rest of records, documents and the watch receiver's data, with a key kept apart from the data
  and its backups, and key rotation (#71, #73).
- Backup, verify and restore (`python -m server.manage backup|verify|restore`) (#16).
- An activity log of who opened, shared or changed what (#21).
- Export everything (#66), delete a profile (#67), remove an account (#68), and repair of profiles left without
  an active owner (#69).
- An account page in three tabs (#88).
- Sign in with OIDC (Authentik, Keycloak, Authelia, Google…): one provider per install, each person's identity linked
  by them or an admin, the provider's two factors counted where its ID token says so, and an optional "Sign in with
  OIDC only" that `server.manage oidc-only off` turns back (#1109).
- Sign in with OIDC's sign-in counting groups an address that carries an IPv4 one (6to4, Teredo) by it, and sweeps the accounts' start times at most once a minute (#1111).
- A security review against OWASP ASVS (`docs/security-review.md`) with its accepted deviations (#79, #81).
- `docker/dev-stack.sh`: a test copy of any branch beside a real install, also as a TrueNAS custom app (#14).
  `--compose FILE` keeps the app definition out of the branch's hands; it fetches only a branch or tag of that
  name and refuses links in the code that point outside it.
- Installs on 32-bit ARM, checked weekly in CI (#80), and weekly dependency updates by Dependabot; the update
  command pulls patched base images (#82).

**Importing in the app (Phase 2)**
- Upload records from the browser on the new Import page: files, folders or zips, streamed and encrypted as they
  arrive, with size and zip-bomb limits (#19, #110).
- Imports run in the background with format detection (#111).
- An importer plug-in contract and registry (#104), with importers for C-CDA (#105), generic lab CSV (#106),
  FHIR R4 bundles (#108), Apple Health `export.xml` (#112), insurer claims from UHC, BCBS and a generic EOB CSV
  (#114), CareSpace / OncoEMR (#115) and Epic MyChart JSON (#120), and SMART Health Links and Cards (#127).
- A preview before an import is saved, showing what is new and what is already there, matched on stable source
  keys (#118).
- Import history with undo (#117).
- Typing records in by hand on the Import page: lab results (#116), then every kind of record the app imports
  (#124).
- Corrections in the app, kept through later re-imports (#119).
- The source of every record, shown in its details (#131).
- The same lab result from two sources (a file and a connected source's sync, say) is flagged in the import preview
  and in the result's details, never merged by itself; once the person confirms it, it shows once, with both
  sources, until they undo the link (#96).
- Unknown lab names are matched during import, with LOINC and similar-name suggestions; the choice is remembered
  (#122).
- Outside connections on the Settings page: every host the install may contact (connected sources with their
  token, revocation and registration hosts, scopes and last contact; Health Link fetches; Health Card issuers'
  keys). All outbound requests go through one gateway that refuses unlisted hosts, and a test fails if any code
  contacts one (#97, #59).
- Claims as FHIR: CARIN Blue Button ExplanationOfBenefit (insurers' patient-access APIs, Medicare Blue Button
  exports) becomes claims and pharmacy fills on the Costs tab, and an "Insurer" connected source pulls them on a
  schedule (#92).
- What a connection pulls is the person's choice (kinds of records, from a date), attachments follow the install's
  rules with a size budget and "fetch anyway", and a connection that stops syncing says so on the profile's main
  page (#99, #101, #102).

**Settings and dashboard configuration (Phase 3)**
- A Settings page per profile on a settings registry: every setting with its default, who may change it and
  Reset to defaults; settings.json moved in once, settings exported and encrypted (#33).
- The Overview's key-lab tiles chosen and ordered by drag, keyboard or buttons (#36); tabs shown, hidden and
  reordered per profile (#40); a per-user default theme (#45).
- Milestones are added, changed and removed on the Settings page, one marked primary (#39). Visits counted as
  workouts are a rules list there: plain text by default, a regular expression as an option, checked for patterns
  that could make matching slow (#43).
- Each person's own time zone and date format, set from the browser on first sign-in and changed in Settings: the
  timeline, Health, Costs, the drawer, the import pages, the journal and the visit summary (its PDF too: "today"
  and the date format are the person's) split days at that person's midnight (#42).
- A watch receiver secret per profile, made and replaced on the Settings page with the upload address to give the
  phone app, so each person's phone uploads to their own profile (#46).
- Saved Trends views (#37): named sets of labs ("CBC", "Liver") kept per profile. Owners and editors save what's
  charted as a view from Trends, switch between views there, and make one the default, which Trends starts with
  instead of the labs set in Settings; views are renamed, changed and removed on the Settings page too.
- Rename where a name is shown (#38): a lab from its Trends chart, a heatmap row or a result in the details; a
  result's source tag under its Trends table; and an import (the source of every record) from its Source line. The
  new name shows on every tab for everyone the profile is shared with, the name in the records stays on hover and
  in the details, and "Use the original name" puts it back. Lab and tag names are the Names settings; an import's
  name is its own (encrypted, schema version 25) and shows in the import history too.
- Unit preferences, per person (#41): lab tests in mg/dL or mmol/L, weights in lb or kg, temperatures in °F or °C,
  on Trends, the Overview tiles, the heatmap and the drawer. Only exact conversions are made (a change of prefix, a
  fixed molar mass for glucose, creatinine, BUN, calcium and magnesium, lb to kg by definition); any other test
  stays in its reported unit, and the reported value is always shown beside a converted one.
- Reference ranges of your own for results whose report gives none (#44): set under Settings → Reference ranges by
  lab and unit, optionally by sex and age band (with a birth date for the age on each result's day). They colour
  those results on Trends, the heatmap, the Overview and the visit summary, always labelled "range from settings";
  a range or flag printed on a report is never replaced, and a result in another unit gets none.

**Sharing and new features (Phase 4)**
- Reminders as a calendar feed (#51): a private iCalendar address per person and profile, made on the Settings page,
  that your own calendar app (iPhone, Mac, Google Calendar, Outlook) subscribes to. It lists upcoming appointments
  and, for labs drawn at a steady rhythm, the next expected draw as a tentative all-day event. Minimal details
  ("Appointment") by default; rotate or turn it off any time. Sanguity still sends nothing: the calendar app fetches.
- Out-of-pocket costs without a finance-app export (#55): type in what you paid, with its receipt (kept as a
  document) and whether an HSA or FSA paid it. The Costs tab lists every amount with where its number came from
  (typed in, a finance export, or a claim's patient responsibility), matches payments to claims by amount, date and
  provider (or by hand), counts each amount once, and totals HSA and FSA spending by year.
- Costs' deductible and out-of-pocket max per plan year (#1127): plan years typed in on Costs (start, deductible, out-of-pocket max, optional family amounts), each claim's share summed against them, with the claims counted; by calendar year with none typed. FHIR claims keep their deductible part for it.
- Costs' bills (#1128): a provider's bill typed in (date of service, provider, amount billed, due date, its file), lined up against the claim with the same provider and date of service: what the plan says you owe, the difference, and the payments matched to that claim; the claim chosen by hand, or "no claim yet".
- Costs' tax-year report (#1136): a tax year's out-of-pocket payments as one zip (a PDF summary by kind and by who was paid, a CSV of every payment, and the receipts named by their rows), previewed first; the calendar year, or from the month set there. Plan years, Bills and the report are found by the command palette (each in its view of Costs since #1163), and an empty Costs page offers Add a bill.
- Costs, clearer (#1163): three views, a Summary of one plan or calendar year with its own year picker (your share of claims, what you paid for care, what's not yet paid, what insurance paid, the deductible and out-of-pocket max, premiums, HSA and FSA), Claims, and Payments and bills (bills first, then the tax-year report, then every amount); premiums apart, never in "out of pocket", defined once; "toward the deductible" on the typed claim and the EOB spreadsheet, read from UHC and BCBS files where they carry it, and "Your claims don't say how much went to the deductible" where none do; a payments spreadsheet (CSV) upload, from an export you download yourself; one plain label for where each amount came from, and nothing that suggests a bank link: Sanguity doesn't connect to banks, cards or HSA accounts.
- A journal of dated notes, symptoms and side effects, with a 0–10 severity and an optional link to one of the
  profile's medications (#49). Entries have their own timeline lane, show as markers on Trends (bigger means more
  severe), can be added from any event's panel, and are listed with filters under Journal. Owners and editors
  write them, viewers read them; they're encrypted, kept when imports are undone, and included in exports.
- A medication timeline (#50): each medication in its own row of the Timeline's Medications lane, as spans from its
  start through each dose change to its stop (or on, where the records give no end), with pharmacy fills marked and,
  when ticked, the same rows under the Trends charts. Its panel lists every listing with its dose, status, prescriber,
  source and RxNorm code, the changes and the fills. It shows what the records say and judges nothing.
- A visit summary to bring to an appointment: one or two printable pages (PDF) with results out of range since
  the last visit (each against its own report's range), trends of the key labs, current medications, upcoming
  appointments and your own questions, kept as a draft per profile (#48).
- An emergency card (#1126), on Sharing → Emergency card and in the profile menu: a printable one-page card (PDF,
  Letter or A4, with a wallet-size cut-out) of the allergies with their reactions, current medications, active
  problems, blood type and emergency contacts, and a short lock-screen image (PNG) of the name, allergies, blood type
  and contacts; files you carry, never a link. Blood type (from a lab result when there is one) and emergency
  contacts are new fields under This person → About.
- Key documents (#1135): a document's drawer marks it as an advance directive, a power of attorney, a POLST, a DNR
  order or organ donation, with where it's kept; the Overview lists them a tap away, the palette finds them by kind,
  and the emergency card says each is on file and where.
- Install as a phone app: a web app manifest and home-screen icons, and a service worker that keeps the app's
  pages so it opens offline. Offline records are opt-in per device (Account), read-only, and deleted on sign-out,
  when the sign-in ends, or when turned off (#56). Needs HTTPS (or localhost).
- Installing it is offered in the app: an **Install app** button in the header when the browser can install it,
  and an "Install on this device" card under Account with the button, Safari's Add to Home Screen steps on
  iPhone and iPad, or a link to the install's HTTPS address when the page was opened over plain HTTP (#56).
- Share links for clinicians and relatives (#47): an owner makes a read-only link to part of a profile (chosen
  sections, labs and dates) under Account → Profiles, for someone without an account. It expires after an hour to
  90 days, can be revoked any time, stops if its maker stops being an owner, and every view is logged.
- iPhone sync through Health Auto Export (#148): the watch receiver takes its REST API uploads on the same address
  as Life Dashboard Companion's, with the profile's secret as a bearer header, and folds them into the same daily
  summary with the Apple Health importer's mapping (HRV kept as SDNN); repeated and overlapping uploads count once.
  Setup steps for both phone apps are on the Settings page's watch card. Garmin, Fitbit and Withings come in
  through Health Connect or Apple Health instead of integrations of their own (#52, #53, #54).
- Notifications, off by default and only to a notification server you run (a self-hosted ntfy server, under General →
  Notifications, with a write-only access token and Send a test): each person gets a topic of their own and turns on
  New results and Dose reminders per profile they can see under Settings → Notifications, and each says only
  "Sanguity: new results for Ben" or "Sanguity: a dose is due for Ben", sent once in the background and retried (#1130).
- Insurance cards (#1137): Settings → This person → Insurance cards keeps each health plan's name, member ID, group
  number and phone numbers, with a photo of the card's front and back (encrypted, metadata taken out); a share link
  shows them only when its maker ticks Insurance cards, and they go with the export and backups. The emergency card's
  Insurance part lists each plan's name, member ID and group number (text only; never on the lock-screen image).
- Insurance cards, easier (#1168): the photos are added as a plan is created (the phone's camera or its photos), the
  card found in each, straightened and cropped in the browser (its corners adjusted by dragging or the arrow keys);
  Read the card suggests the member ID, group, plan name, pharmacy and phone numbers by the server's text recognition,
  and the imported claims suggest a plan, each used or left, none saved by itself; type and order, policyholder, dates
  (ended plans under Past), RxBIN, RxPCN, RxGroup, payer ID and website, links to Costs' plan years and claims, and
  what the emergency card says of it; Show at the desk shows a card full screen, offline too.
- Searchable scanned documents (#1129): scanned letters and reports are read on the server by Tesseract (in the
  Docker images, with English), as they're added and in one background pass over those already there, so the
  Timeline's search and the palette find them by their words; a PDF with its own text uses it. The text is kept
  encrypted, only for finding the document, behind "Text found by text recognition" in its drawer. Other languages
  in Settings → General → Text recognition: a language file imported, or downloaded from the tesseract-ocr project
  once an admin turns that on (listed under Outside connections).
- New server settings (#1159): a URL base (Sanguity under a path behind a reverse proxy: cookies, redirects, the
  sign-in provider's return address, share links, calendar feeds and notifications' Click use it), an outbound HTTP or
  SOCKS5 proxy for every outside connection (with a bypass list, a username, and a write-only password the
  environment may manage, `OUTBOUND_PROXY_PASSWORD`), the log level (Info, Debug, Trace; never health data), built-in
  HTTPS from a certificate and key in the data folder (checked before it's saved, its names and expiry shown, warned 30
  days ahead), each tried at the next start and kept once healthy; and, on General → This server, the server's name
  (the title and the top bar), an opt-in check for new versions (GitHub's releases only, listed under Outside
  connections) and the time zone, date format and units new people start with. The container's nginx serves under
  the URL base (written from the settings file at start, and reloaded when it changes), so the reverse proxy in front
  may forward the path as it is (a checkout install's, `compose.yaml`'s, needs it taken off, #1178); built-in HTTPS is the app's port 8443, a field in the TrueNAS and Unraid templates
  (empty: not published) and a mapping to uncomment in `compose.release.yaml` and CasaOS's.
- Outside connections you control (#1167): a switch per kind (connected sources, Health Link fetching, the sign-in
  provider, notifications, provider directory updates, text-recognition downloads, the update check) and "No outside
  connections at all" over them, any host blocked, each listed host tested (its name, a connection and TLS, through
  the outbound proxy, which is set here), and the recent contacts filtered by kind, host and date, or cleared (asked
  first, logged). All enforced in `server/net.py`, the one way out; a feature that can't work says why, and the
  sign-in page drops the provider's button while it's off (with Sign in with OIDC only, it says how an admin gets back
  in). A test reaches each host at its own scheme and port.
- HSTS for built-in HTTPS (#1177): a setting beside its others on Needs a restart, off by default. On, its port sends
  `Strict-Transport-Security: max-age=31536000` on every answer (the plain-http port never does); its help, and the
  confirmation as it's turned on, say it holds the whole host name to HTTPS for a year, its plain-http port included.
  Behind a reverse proxy, the proxy sends HSTS (README, `docs/security-review.md`).

**Releases**
- Tagged releases with this changelog, and a published multi-arch image, `ghcr.io/sanguity/sanguity`, for
  linux/amd64, linux/arm64 and linux/arm/v7 (#63).
- `compose.release.yaml`: an install from the published image, without a git checkout or a local build. With no
  command, the image runs everything in one container (`docker/allinone.py`).
- Install templates for the TrueNAS, Unraid and CasaOS app catalogs in `deploy/` (#64), not yet submitted.
- CI upgrades the previous release's data to the current code on every pull request.
- CI starts the released image under a URL base (`/sanguity`) with a self-signed certificate and checks it through
  nginx and on built-in HTTPS (pages, the service worker, sign-in, a share link, a calendar feed, headers, limits and
  redirects), and runs text recognition's security test with the image's own Tesseract (#1178). Built-in HTTPS sends
  `/` and the base without its slash to `<base>/`, as the image's nginx does, and sends the pages' files with nginx's
  types (the image's Python sent its fonts as `application/octet-stream`).
- A GitHub release's notes are the app's overview (`docs/release-notes/X.Y.Z.md`) and the upgrade notes, with a link to
  this changelog for every change, checked in CI to fit GitHub's 125,000 characters (#1179). The release is made as a
  draft before the images are pushed, and published after them, so a failure can't leave images without a release.
- 0.2.0 is the first public beta, and says so in words, not in its version: the GitHub release's title ("Sanguity 0.2.0
  (beta)"), a "What beta means" in the release notes and the README, and a small "beta" tag beside the version in the
  footer and on About, all from one setting (`STAGE` in server/general.py) (#1196).

### Changed
- The emergency card is your own (#1162): nothing goes on it by itself; its editor suggests from the records (allergies, medications with their dose, conditions, blood type, care team, insurance, key documents) and you add, reword, reorder and remove lines, with critical alerts in bold at the top, a full legal name and personal details, each section placed on the printed card (a full page or a folding wallet card), the lock screen or both, a note when the records have new suggestions, and an optional offline QR code of the card's text.
- The emergency card's PDF keeps each section heading with its first line, and each line whole, at a wallet card's fold and a full page's end: what doesn't fit moves on together, and "and N more" still counts it (#1174).
- The static files' budget (stylesheets, fonts and icons as sent) is 320 KB, up from 310 KB, to give 0.2.0's new features room for their styles.
- A new top bar on every page: the records' tabs, an **Add** menu (import records, connect a source, type records
  in, a journal entry) and your own menu (visit summary, share links, settings, account, light or dark, log out),
  in one row; the build and sync line moved to the page's foot. Settings is now a sidebar of groups (this
  profile's dashboard, labs and ranges, milestones and activity; your display and calendar feed; watch and scale,
  connected sources, outside connections), one group at a time, with **Find a setting** to search them all.
- Records are stored in the database instead of a pre-built `data.json` per profile (#103), which the in-app
  import, undo and corrections need. The page shows the same thing as before.
- The default ports are 8730 (web app) and 8731 (phone uploads) instead of 8080 and 8081.
- A crimson drop logo (#107, #109).
- One period for the records tabs (#171), in the bar above them on every tab with time: All, 5 years down to 30
  days, since each milestone (the primary one has its own button), a calendar year, or dates of your own. Picking
  one on a tab keeps it on the others and on the next visit; Costs groups that period's claims by month or by year.
  A period picked on the old Health tab gives way to this one.
- Trends and Lab heatmap are one **Labs** tab, with a Chart / Heatmap switch, and Health is **Body and activity**
  (#172). Saved views, names, units and ranges are unchanged; links to `#trends` and `#heatmap` open Labs as charts
  or as a heatmap, and a saved tab layout puts Labs where the first of the two was, hidden only if both were.
- An **Admin** page for admins, in your menu, with a sidebar (#167): accounts and requiring two-factor sign-in,
  connected-source apps and their sync defaults, the provider directory, lab name matches, outside connections and
  the install's activity. They left Account, Settings, Connected sources and Find your provider, and their old
  addresses open them there; those pages now say what you can do, or to ask your admin, instead of naming server
  settings and commands. The Watch and scale card no longer shows a stray "null" (#175).
- Settings: each group says under its title whose settings these are (this profile's, for everyone it's shared
  with, or just yours) instead of one intro card that was wrong for Display and the calendar feed. One **Save**
  per section, with **Discard changes**, replaces a Save per setting; a change not saved yet is marked, and so is
  its group in the sidebar. On a phone the page title in the top bar is no longer cut off, and each key lab is
  one row, its moves and Remove in a small menu (#174).
- Add → Journal entry opens the form for a new entry from any tab (from another page, it opens the records page
  with the form), and the journal's list, with its filters and search, has a home on the Timeline tab between the
  timeline and the events (#173).
- A **Sources** page, in your menu, with a sidebar (#166): an **Overview** of every way records reach the profile
  (its portals and health plans, its phone and watch, its latest uploads) with when each last brought something and
  the warning of a source that stopped syncing; **Upload files**, **Type records in** and **Paste a Health Link**
  (the Import page's tabs); **Portals and health plans** (Connected sources), where finding your provider is part of
  connecting one, with each vendor's setup steps in one place, Admin; **Phone and watch** (Settings → Watch and
  scale, now with when the phone last sent something); and the **Import history**. The Add menu's items open their
  sections, and the old addresses (`import.html`, `connect.html`, `providers.html`, `settings.html#watch`) open the
  matching one. The import history says again who imported each import and when.
- A **Sharing** page, in your menu in place of Visit summary and Share links (#168): for the profile picked at
  its top, a sidebar of People (who has access and as what, sharing with an account, changing roles, leaving),
  Share links, Calendar feed, Visit summary, Export everything and Activity, with renaming and deleting the
  profile, and making a new one, set apart under Profile. They left Account's Profiles tab, Settings and the
  visit summary page, and their old addresses open them here. Someone who can only view a profile sees who has
  access, the visit summary and their own calendar feed, and no owner's controls; any member can now see who
  has access to a profile (`GET /api/profiles/{id}/members`), and only owners change it.
- Settings is how things look and Account is you (#169). **Settings** keeps this profile's Dashboard, Labs and
  ranges, and Milestones and activity, and your own Display (theme, dates and time zone, units); someone with no
  profile yet now has their Display settings there too (`GET /api/settings/user/sections`,
  `POST /api/settings/user/reset`). **Account** is a sidebar of two groups: Sign-in and security (password,
  two-factor sign-in, passkeys, where you're signed in) and This device (installing Sanguity, offline records).
  Every old address of what moved still opens its new home, also when followed from within the page.
- **The profile picker is in the top bar** on every page about a profile (#170): the records, Sources, Sharing
  and Settings, each profile by its name and your role (owner, editor or view only), or a plain label when you
  have only one. Sources, Sharing and Settings dropped their own Profile choice; Account and Admin have none.
  Switching it redraws the page for that profile in the same section and switches it on every page; an address
  with `?profile=2` still opens that profile, and now opens it on the records page too.
- Shorter help text on the records tabs, Sources, Sharing and Admin (#176): each card leads with one short line
  saying what it does, and the rest of its explanation is behind a **More about this** toggle, the same on every
  page and still read by screen readers. What you need to decide safely stays in the lead: that undoing an import
  removes what it brought, that anyone holding a share link can open it, that an export holds everything, and the
  "not medical advice" notices.
- One look for each kind of control (#193): choices where exactly one is picked (the period presets, Labs' Chart
  or Heatmap, Costs by month or by year, the events' sort, the journal form's kind, and Settings' theme, units and
  sex for reference ranges) are segmented controls, the chosen one tinted, underlined and bold. Things shown or
  hidden one by one (the Timeline's kinds, Costs' HSA and FSA filters, the journal's kinds and "Only the dates
  shown", and the Labs charts' Procedures and imaging, Medications and Journal) are toggle chips: shown is filled
  with the kind's colour and has a check mark, hidden is only outlined with its key grey, rather than faded. The
  journal's kind filter is now a chip per kind instead of a list. Both read clearly in dark and high-contrast modes,
  with a visible focus ring.
- Keyboard and screen-reader basics on every page (#209): **Skip to content** is the first thing Tab reaches on
  every page with the top bar; the browser tab's title names what's shown ("Labs · Ben · Sanguity", "Settings:
  Display · Sanguity"), and a tab or group opened from a link or a sidebar is said aloud. Saves and errors on
  the records page, Sources, Sharing, Settings, Account and Admin are said through one shared status line,
  errors at once. When the details panel covers the page on a phone, the page behind it can't be reached until
  it's closed. With less motion asked for in the system's settings, transitions and smooth scrolling are off.
  Opening an event from the timeline's list with Enter no longer closes it again straight away.
- **The records tab is in the address** (#208): `#overview`, `#health`, `#timeline`, `#labs`, `#labs-heatmap`
  (Labs as the heatmap) or `#costs`, beside `?profile=2`. Picking a tab, or a tile or button that opens one, adds a
  history entry, so Back and Forward move between tabs; a reload or a copied link opens the same tab. The old
  `#trends` and `#heatmap` still open Labs, an address with no `#` still opens the tab last used, and switching
  profile opens that profile's last tab. The "See them on Labs" and "See them on the timeline" links after an
  import name the profile and tab.
- The phone layout is tested at 375 px on every change (#61): the browser check opens every records tab (with its
  filters open, an event's details and the top bar's menus), every group of Sources, Sharing, Settings, Account and
  Admin, the sign-in page and a share link's page, in light and dark, and fails if the page scrolls sideways or a
  button, link or field is cut off at the screen's edge or overlaps another.
- The Timeline's kinds (#189): each kind's chip has a **⋯** menu with **Show only** that kind and **Show all**, so
  "just labs" is one choice; right-click on a chip, or the keyboard's menu key, opens it too. A **Show all** button
  follows the chips while any kind is hidden. A screen reader hears each chip's kind, count and state ("Visits, 31,
  shown"), and focus stays on the chip or menu used. Which kinds are shown is still kept per profile.
- Labs: the name filter beside its list (#192). **Filter lab names** is at the top of the lab list, with how many
  labs match ("3 of 12"), above what's selected, Clear, Defaults and the saved views, which stay in view while the
  list scrolls; the heatmap has the same filter above its rows. The records bar's search box is the Timeline's
  alone, and words typed in either no longer hide medications under the Labs charts. Procedures and
  imaging, Medications and Journal are grouped as **Show on charts:**, apart from the legend.
- The period has one way to pick it (#191): the preset buttons (All, 5y … 30d and the primary milestone) and one
  **More…** menu with the other milestones, the calendar years and **Custom dates…**, worked by mouse or keyboard
  and never cut off. Only one shows as chosen, a button or More… naming what it picked, and the period is said in
  words beside them ("Last 2 years", "Apr 14, 2025 – today", "2025"). The date boxes show only for custom dates (or after
  dragging a chart to a range of its own), with **Clear dates** to go back; custom dates are kept on a reload.
- **Confirmations in the app's own dialog** (#210), not the browser's pop-up: removing a passkey or an account,
  turning off two-factor sign-in or a calendar feed, revoking a share link, a new watch secret, resetting settings
  and the rest now ask in a window that follows light and dark mode, with a title, Cancel and a button named for
  what it does ("Remove passkey", "Turn off feed"). One that can't be undone is red and starts on Cancel; Escape
  cancels, and focus goes back to the button you pressed. Removing an account that alone owns a profile asks for
  the new owner in the same window. The note after signing in with a recovery code is on the sign-in page, with a
  Continue button, and a Dismiss on Admin that fails says so beside it.
- **Every chart has a table, and out of range isn't shown by colour alone** (#60): **Chart | Table** beside each
  Labs chart, the lab heatmap, each card on Body and activity and both Costs charts shows its values as a table
  instead (the heatmap's **Grid | Table**, a table with a row per lab and a column per draw day); the Timeline's chart says its
  events are listed under it. A Labs or Body and activity chart takes keyboard focus: ← and → step through its
  points with the same readout and tooltip as hovering, said to screen readers, Home and End go to the first and
  last, Escape lets go. An out-of-range result is marked ▲ (above its range) or ▼ (below) on the Labs charts, the
  heatmap's cells, the Overview's sparklines and the visit summary's trends, as well as in red.
- Filters say what they leave out (#190). Whenever a tab's filters narrow what it shows, one line says how ("Showing
  9 of 11 kinds · matching “visit”") and ends in **Reset filters**, which puts that tab's filters back but not the
  period: under the records bar on the Timeline (still shown on a phone with the panel closed, where the button reads
  **Filters (2)**), under the Labs name filter, under each Costs list's filters and in the journal's card. The
  Timeline's counts and the Costs lists' totals then say they're for what's shown. Reset filters replaces the
  Timeline's **Show all** button and the Costs lists' **Clear filters** and **Show everything**; each kind's ⋯ menu
  still has Show all.
- The visit summary's PDF says **High** or **Low** beside a trend's Now value when it's out of range, not by red
  alone, so a black-and-white print shows it; the trends table's columns are rebalanced so it fits (#213).
- A Labs chart's reference band follows each result's own range instead of one range for all its results: when they
  differ (two labs, or a lab that changed its range), the band steps with them and a line under the chart's name says
  so, "Reference range differs between results: 0.7–1.3 and 0.6–1.2 mg/dL", compared after any unit conversion; the
  chart's table gives each row its own, and the Overview's sparklines and the heatmap's row names follow suit (#58).
- **Backups in Admin** (#200): **Admin → Backups** says when the newest backup was made, how big it is and where it
  went, and warns when it's late or the last one failed (on every Admin group, beside Backups in the sidebar and on
  the Admin menu item). **Back up now** and a schedule the app keeps (off, daily or weekly, keeping the newest N of
  its own backup files and nothing else in the folder) run in the background. **Check a backup** restores one into a
  temporary folder beside it, compares it with the row counts its manifest now records, says whether it's good and
  deletes the copy; it never touches the live data (also `python -m server.manage check FILE`). Turning the schedule
  off, or keeping fewer, asks for the fresh check. Restoring stays a command-line step with the app stopped.
- Connecting a patient portal or health plan is easier to set up (#165). **Admin → Connected-source apps** walks an
  admin through registering this server's app with each kind of vendor (Epic, Oracle Health, health plans, other
  SMART on FHIR servers) in numbered steps: what to look for on the vendor's developer site, the values to paste
  with Copy buttons, the form, and **Test this connection** as the last step. A source can be marked **Waiting for
  the vendor's review** (before the vendor has even given a client ID); Portals and health plans then says it's
  coming and to upload the portal's export meanwhile, with a link to Upload files, instead of a connect button.
  Upload files says that an iPhone's Apple Health export holds the Health app's Health Records, and the Apple
  Health importer now brings them in with the same import (the FHIR files in `clinical-records/`); the FHIR
  importer now reads allergies, immunizations and procedures too. docs/provider-directory.md has a place for
  systems known to work, from people's reports. Schema version 30.
- **A getting-started guide, from a fresh install to a profile with records** (#199): after setup, and whenever you
  sign in to an empty profile of your own until you finish or skip it, **Getting started** walks you through whose
  records the profile holds (its name), bringing in the first records (upload an export, connect a portal or health
  plan, or type them in, each on its own Sources section, with **Back to the guide**), a phone (optional), then the
  Overview. Every step can be skipped, and the guide stays in your menu. Someone given another person's profile gets
  none of its owner's steps: an editor starts at the first records, a viewer is told its owners and editors set it
  up. Empty places say what would appear there, with one next step: an empty profile (**Get started**), each records
  tab with nothing to show (lab results, a phone, claims and payments; the Timeline's **Show everything**), Sources'
  Overview and Import history, share links and the journal. The Overview no longer says everything is in range when
  there are no lab results, and the records page's footer no longer reads "undefined · built" for a profile of
  imports.
- **Big records stay fast** (#201): performance budgets, written down in
  [docs/performance.md](docs/performance.md) and checked in CI by `tests/test_performance.py` on ten years of
  fictional records (`demo/generate.py --big`: 5,000 lab results, 2,000 claims, 1,000 documents, ten years of watch
  data): the records data's size and time, an import of a large export and of a ten-year Apple Health export, a
  connected source's first pull, and each tab's first draw, on a desktop and on a phone-speed CPU. Body and activity
  draws ten years of watch data in a tenth of a second instead of two (eight on a phone); Costs lists 200 amounts at
  a time under its out-of-pocket card, with **Show 200 more**, like its claims; and a big profile's own export
  imports again (it was "not recognised" once its payments filled the first 64 KB).
- **An anonymised sample of an export, for an importer** (#34): `tools/anonymise.py` copies an export (a file, a
  folder or a zip: C-CDA, FHIR, Apple Health, Epic MyChart, CareSpace, lab and claims CSV, claims JSON) with the
  names of people and organisations, identifiers, addresses, phone numbers and emails made up (the same everywhere
  they appear), every date moved back by one random number of whole weeks, birth dates kept to the year, notes and
  messages replaced and documents swapped for placeholders, and keeps the files, fields, codes, units, values and
  ranges, so the copy still imports. It says what it changed and which kept text to read before sharing, and
  refuses PDFs, unsafe zips and XML entities. [docs/anonymising-exports.md](docs/anonymising-exports.md) is honest
  about what it misses; CONTRIBUTING and the portal-export issue form point to it.
- **The security review covers everything on `main`** (#203): [docs/security-review.md](docs/security-review.md)
  now reviews uploads and imports, connected sources and outside connections, SMART Health Links, settings, the
  journal, costs, the visit summary, calendar feeds, share links, phone uploads, offline records, the Admin page and
  backups against the same ASVS chapters, with a table of what an owner, editor, viewer, admin and share-link holder
  can reach. Fixed on the way: nginx keeps no access log (its request lines named uploaded files, provider searches
  and a connected source's sign-in code); a working share link or calendar feed opens even while wrong tokens from
  the same address are being slowed down (behind a reverse proxy everyone shares one address, so a stranger could
  shut every holder out); and a failed import, pull or request is logged with where it happened but not the
  exception's message, which can quote a file's name or a record. `tests/test_security_refresh.py` lists every
  route with the role it needs and every database column as encrypted or plain on purpose.
- **Accessibility reviewed to WCAG 2.2 AA** (#202): every page against each criterion, recorded in
  [docs/accessibility.md](docs/accessibility.md) with what's still open (a real screen-reader pass). Grey and blue
  text and the blue and red buttons' white text pass 4.5:1 in both themes, and a text field's edge 3:1; the rows
  that opened something by mouse only (the Overview's lists, the Timeline's events, claims, paid amounts, a
  medication's listings) and the Costs column sorts are buttons; focus shows on menu items and date fields and is
  scrolled clear of the sticky bars; the ✎ is a 24 px target; the Overview and Costs fit 320 px. The browser check
  runs axe-core's WCAG A and AA rules on about a hundred pages and states in light and dark, failing on a serious
  finding, and walks every page by keyboard, at 320 px, with wide text spacing and in forced colours.
- **Blood glucose, from a meter or a continuous glucose monitor** (#181): the phone receiver reads glucose from both
  apps (Health Connect's blood glucose through Life Dashboard Companion, Apple Health's through Health Auto Export,
  in mg/dL or mmol/L by the exact conversion of #41) and keeps every reading, so repeated uploads count once. Body and
  activity gets a Blood glucose card and tile: a meter's readings as points, and each day a CGM was worn as its low to
  high range and average, with the hours that had readings (a sensor gap shows) and time below 54, below 70,
  70–180 and above 180 mg/dL, labelled as the standard published ranges, not advice. No five-minute reading reaches
  the page, only the days. Chart | Table and keyboard stepping like the other charts; lab glucose stays a Labs series
  and is drawn alongside only when asked. A reading is a CGM's by its specimen when it says so, otherwise by how often
  its source reads (`server/glucose.py`). The performance budgets' big fixture has three years of meter readings and
  CGM days.
- **Immunizations and allergies from FHIR records and SMART Health Links** (#179). Immunizations are a kind of record
  of their own: the vaccine and its CVX code, the date, the dose number (and the series' doses where given), the
  amount, route, site, lot, maker, who gave it and where, as recorded. They come from FHIR `Immunization` (portals'
  exports, Apple's Health Records), from SMART Health Cards (a vaccination card's doses, which have
  no ids, are keyed by their day and vaccine code so a card imported again is found as a duplicate; a dose with only
  a CVX code is named in plain words for the common vaccines), from a C-CDA's Immunizations section (refused and
  planned ones left out), and typed in (**Sources → Type records in → Immunization**). They have their own lane and
  chip on the Timeline, in a colour of their own (3:1 against the page in light and dark), open in the drawer with
  what the record says, and are listed on the Overview, newest first. Allergies from FHIR `AllergyIntolerance` and
  C-CDA are read into one shape (`common.allergy`): the substance, its reactions, the severity and criticality and
  the status as recorded, and the Overview lists them in an **Allergies and intolerances** card under the problem
  list (no longer in it). The FHIR importer also reads `MedicationDispense` (pharmacy fills, beside their
  prescription on the medication timeline, #50), booked `Appointment`s (upcoming visits) and `ImagingStudy` (an
  imaging event, unless a report in the upload describes it), and `Procedure` stays a procedure. The import preview
  and the import history list immunizations, allergies, other problems and upcoming appointments. Records imported
  from FHIR on a build of `main` between #165 and this change have their immunizations as procedures; undo that import
  under **Sources → Import history** and import the files again to have them as immunizations (no release had them
  as procedures, so there is no migration). Connected sources don't pull these types yet.
- **About this person** (#194): a profile's birth date, the sex labs base reference ranges on (female, male or not
  set, kept apart from gender identity, which Sanguity doesn't ask for) and a dated height history are together under
  Sharing → About this person. Heights are typed in cm or in feet and inches, kept in cm, and shown in your units
  (Settings → Units has a choice for heights now, which also converts a clinic's height chart between cm and inches);
  heights a clinic recorded in the records are shown beside the history and added to it only on request. Each detail
  is optional and encrypted; owners and editors change them, viewers see them, and a share link shows them only when
  its owner ticks "About this person". The birth date and sex your own reference ranges use (#44) moved here from
  Settings → Labs and ranges once, for every profile (schema version 30), and an export from before still loads them.
  The records page has helpers for what's built on them next (age on a day in years and months, the sex for ranges,
  the height in effect on a day; `www/js/person.js`, `server/person.py`).
- **Home blood pressure beside clinic readings** (#180): the watch receiver keeps each blood pressure reading a
  home cuff writes to Health Connect or Apple Health (time, both pressures, the pulse when the cuff gives one), from
  either phone app, a reading sent again or by both apps counted once, and sums each day up (readings, average,
  highest). Body and activity has a blood pressure card: each reading's two pressures as a pair of points, at home
  and at visits told apart (the visits' from the records' systolic and diastolic series), weekly averages over a long
  period, the latest readings listed with their time and source, Chart | Table and the keyboard like the other
  charts; a clinic reading keeps its report's flag, and nothing else is judged. A blood pressure chart on Labs links
  to it. The receiver's store adds a pulse column to its readings as it loads an older one.
- **Body temperature and blood oxygen in full** (#184): the watch receiver keeps each body temperature reading from
  either phone app, in °C whatever unit it came in, and sums each day up (average, highest). Body and activity has a
  small card for each: a thermometer's readings, and the phone's daily blood oxygen as a band from the day's low up
  to its average, each beside the readings taken at visits from the records, told apart, with their list,
  Chart | Table and the keyboard. Temperatures are shown in °F or °C as chosen under Settings → Units (or as the
  records give them), the visits' converted exactly. The temperature and SpO2 charts on Labs link to them.
- **Menstrual cycle tracking, opt-in** (#183): periods, flow, ovulation tests, cervical mucus and spotting from
  Health Connect (Life Dashboard Companion) or Apple Health (Health Auto Export). Off for every profile until one of
  its owners turns it on under Sources → Phone and watch; until then the watch receiver takes these records out of
  each upload before archiving it, so nothing of them is kept, not even in `raw/`. Sexual activity is never kept, on
  or off. On, they're kept in the receiver's sealed store and its own `cycle.json` (never in `daily.json`) and shown
  to owners and editors, not viewers: a Timeline lane of their own (periods as bars, the rest as marks), the drawer,
  and a row under the Labs charts when "Cycle tracking" is ticked under Show on charts. Never in a share link; in
  Export everything and the visit summary only when ticked, each time. "Delete all cycle data", and turning it off,
  delete the receiver's copy and rewrite every archived upload without them; the card says what deleting can't reach
  (backups made before, files already downloaded, uploaded Apple Health exports, the phone). The words describe what
  was recorded; nothing predicts a period or a fertile window.
- **ECG recordings and irregular rhythm notifications from a watch** (#182): a Timeline lane and kind of their own
  ("ECG & rhythm"), from Health Auto Export's ECG and Heart Rate Notifications automations (the receiver keeps each by
  its start, so one sent again counts once) and from an uploaded Apple Health export (its `electrocardiograms/`
  files and export.xml's notifications); the same recording both ways is one event. The drawer shows what the device
  said: its classification word for word, the average heart rate, symptoms, the device, lead and software version,
  and nothing of Sanguity's own. A recording's trace is drawn small with a time and mV scale, loaded only when its
  drawer opens (the samples are kept apart, sealed, and never in the records page's data); it takes focus with a
  text summary, the arrow keys step through it saying the voltage, a table sums it up and **Download as CSV** gives
  every sample. Never in a share link or the visit summary. Health Connect has no ECG type. The name and birth date
  at the top of Apple's ECG files are never kept, and `tools/anonymise.py` replaces them in a sample.
- **The Sleep tile's stages in minutes** (#216): on Body and activity, the line under the average sleep said
  "1 min deep · 2 min REM", the nights' average hours rounded and called minutes; it now gives the minutes, as the
  sleep chart's tooltip and table do ("72 min deep · 105 min REM").
- **Respiratory rate and cardio fitness (VO2 max) on Body and activity** (#226): the watch receiver reads VO2 max from
  both phone apps (Health Connect's Vo2Max through Life Dashboard Companion, Apple Health's through Health Auto
  Export) and the Apple Health importer from an uploaded export, beside the respiratory rate all three already
  brought, the same readings giving the same days whichever way they came. Body and activity has a small card for
  each: the phone's daily respiratory rate beside the rates taken at visits (the records' vitals), told apart, a
  report's flag kept; VO2 max as the watch estimates it, in mL/kg/min, without fitness levels of Sanguity's own.
  Chart | Table, the keyboard and weekly averages over a long period, like the other cards.
- **Heart rate zones on workouts** (#197): the commonly published five zones, from a maximum heart rate typed in About
  this person (a new optional field, for owners and editors) or else the common estimate, 220 minus the age on each
  workout's day, labelled so; nothing without a birth date or a maximum, and the page says how to add one. The watch
  receiver keeps each workout's heart rate from both phone apps (Health Auto Export's minute-by-minute readings, or
  only its average and highest; the heart rate samples Health Connect holds for the session's time) as seconds at each
  bpm, and the app works out the minutes in each zone when the page asks (`server/hrzones.py`), so the readings never
  reach the page; an uploaded Apple Health export brings each workout's average and highest. A workout's details show
  the time in each zone with its heart rate range, or its average and highest against the zones; Body and activity has
  a card of the minutes a week in each zone, with Chart | Table, the keyboard, and the period's workouts listed, each
  opening its details. The receiver's store adds a column for it as it loads an older one, reading its earlier
  workouts' heart rate again once.
- **BMI over time** (#195): with a height in About this person, each weight on Body and activity (the smart scale's
  and the clinic visits') has its BMI, worked out with the height in effect on its day: a chart under the weight's,
  the latest in a tile, and a column in the card's table. The number only; the WHO's categories for adults (under
  18.5, 18.5–24.9, 25–29.9, 30 and over) only when turned on, named as the WHO's and remembered per profile, and never
  for a weight taken under 20, whose BMI also needs a height from the 3 months before it.
- **Children's growth charts** (#196): for a profile with a birth date and a sex used for reference ranges, Body and
  activity (with or without a phone) has a Growth charts card: weight, length or height, BMI from 2 and head
  circumference under 2, each measurement taken before 20 over the published percentile curves for age and sex, with
  its percentile in the readout, the table and a list of the latest. The WHO Child Growth Standards from birth to 2
  years and the CDC growth charts from 2 to 20 (BMI for age from the CDC's 2022 extended charts), as the CDC
  recommends, picked as a pair; the tables are bundled (`www/js/growth-lms.json`, fetched only for such a profile) with
  their sources, versions, licences and checksums in [docs/growth-charts.md](docs/growth-charts.md): the CDC's are
  public domain, and the WHO's come from the WHO's own `anthro` package, which the WHO licenses under GPL-3 (its
  who.int tables are CC BY-NC-SA, which isn't bundled). About this person has an optional due date, for a baby born
  early: before 2 years the charts use the corrected age. A child's BMI (#195) says its percentile for age. Weights
  under 50 lb from C-CDA, Epic MyChart and CareSpace records are no longer left out, and C-CDA brings head
  circumference. Where measurements fall, sourced and labelled; never what that means.
- **Connected sources pull immunizations, allergies, pharmacy fills and appointments** (#228): four new kinds to choose
  per connection (Immunization, AllergyIntolerance, MedicationDispense and booked Appointments), and documents now
  read ImagingStudy too. Their scopes are in the defaults the setup screen and its walk-through give (SMART v1 `.read`,
  or `.rs` where discovery says v2; an insurer's stay claims alone; a discovery that lists its scopes type by type is
  taken at its word). They come in as an upload of the same records would, with the same source keys, so a portal's
  export file and a sync count each once. Turning one off stops it being pulled and can remove what it brought, as for
  the other kinds: an appointment, an allergy or a pharmacy fill is told apart from a planned visit, a problem or a
  claim's fill by the resource it came from. A source set up before says which kinds its scopes leave out; connections
  made before ask to sign in again only when someone turns one of those on. The fake SMART server serves each.
- Uploaded Apple Health exports bring in the same new measures as the phone apps (#223): home blood pressure (each
  correlation, with the cuff's pulse when it's there), body temperature and blood glucose (meter or CGM, decided as
  for Health Auto Export) from `export.xml`, summed up by the receiver's own code, so an upload and the app give the
  same days and a reading both brought is listed once. Heights from the phone are offered on About this person beside
  a clinic's, marked as from the phone, each with "Add to the history"; none is added by itself. Cycle records are
  read only for a profile with cycle tracking on, kept as the import's own (undoing it removes them) and never in the
  watch summary; turning tracking off or deleting deletes them, a waiting preview's too. The import preview counts
  the new kinds (cycle records only there).
- **Backups include the phone and watch data** (#227): each profile's watch receiver database, copied as the receiver
  last saved it (still encrypted), and every upload it archived, so home blood pressure, glucose, ECGs and the rest
  are no longer left to a copy of `WATCH_DIR`. The app reads the receiver's folder read-only for it (`compose.yaml`,
  `compose.release.yaml` and the templates mount it so; only `keys/` stays writable). **Check a backup** opens and
  counts it too, and `server.manage restore` hands it to the receiver, which puts it back when it starts, keeping what
  it had aside. **Admin → Backups** says what's in a backup and what isn't, when the receiver last saved, and how many
  uploads came after that. Installs without a phone are unaffected.
- The new measures in the visit summary, share links and Overview tiles (#225): home blood pressure (since the last
  visit: count, average, highest and the readings), glucose by day (a CGM's time in the standard published ranges,
  labelled as the standard), body temperature, blood oxygen, respiratory rate, VO2 max, immunizations, ECGs (what the
  watch said, never the trace) and BMI with a child's growth percentiles (server/growth.py, the page's own tables) are
  sections of their own in the summary's preview and PDF and on a share link's page, each offered only when the
  profile has some and unticked by default; cycle tracking stays the summary's own (#183) and is never offered for a
  link. Settings → Overview → Home readings puts blood pressure, glucose and temperature tiles after the key labs.
  Export everything now carries each ECG's samples (`watch/ecg/<key>.json`), and loading the export keeps them.
- **Home readings typed in** (#224): Sources → Type records in has a form each for blood pressure (systolic,
  diastolic, pulse), blood glucose (mg/dL or mmol/L, and a meal note only if chosen), temperature (°F or °C) and blood
  oxygen taken at home, and for a height. Values a home device can't read, a unit chosen wrong ("looks like mg/dL"), a
  diastolic above the systolic and a date after today are refused, saying why. The readings join the phone's on Body
  and activity's blood pressure, glucose, temperature and blood oxygen cards, said to be "Typed in" in the lists,
  tooltips and tables; one the phone sent already is left out, and one a visit recorded is shown once. Typed again
  for the same date and time, a reading replaces the one before; undoing the save takes them away. A height goes into
  About this person's history, where it's changed or removed (an undo leaves it, as it leaves every setting).
- **Typed-in glucose and blood oxygen in shares** (#232): the visit summary's and share links' glucose and blood
  oxygen sections list the readings typed in at home beside the phone's: each glucose reading with its time and meal
  note (in mg/dL or mmol/L as chosen), each blood oxygen reading beside the watch's daily average and low; one the phone
  sent too is listed once, and the notes say the readings were sent by a phone app or typed in; the two sections are
  now called "Blood glucose at home" and "Blood oxygen at home", as blood pressure's and temperature's are. Without CGM days the
  glucose table leaves out the time-in-ranges columns. The Overview's glucose tile says when its reading was typed in,
  with the meal note, and Body and activity draws typed-in glucose for a profile without a phone's. Typed-in readings'
  times are listed as typed (the clock's time), no longer moved by the phone's time zone.
- **Vital signs from Epic visit records**: an Epic MyChart export's visit records (C-CDA) now bring the vital
  signs taken at each visit (blood pressure, heart rate, temperature, blood oxygen, respiratory rate, height, BMI
  and head circumference) into the same Vitals series the C-CDA and FHIR imports make, where before only body
  weights came; the same reading repeated in several visit records counts once. CareSpace exports that name their
  vitals by LOINC's long names ("Intravascular systolic Arterial system Pres Pt Qn") now bring their blood pressure
  too. Vitals of the same value taken twice on one day are both kept, from every source (lab results still count
  the same value on the same day once). Re-import an Epic export, or rebuild the setup build, to get them.
- **Targets of your own for home readings** (#234): Sharing → About this person has a "Targets of your own" card where
  owners and editors type in a target for each home measure, as the person's care team gave it (blood pressure,
  systolic and diastolic; glucose meter readings; CGM time in range; body temperature; blood oxygen; weight), each with
  a low end, a high end or both, and optionally who set it and when; each is set, changed and cleared on its own, typed
  in the person's units and kept in one unit (mg/dL, °C, kg), sealed with the profile's settings. Body and activity
  then draws each on its card's chart as a band or line, labelled; marks readings at home outside it ▲ or ▼ with "above
  your target" or "below your target" in its table, list and tooltip (readings taken at visits keep their own report's
  flags); and says how many of the period's readings at home were above or below it. CGM days show the time in the
  person's own range beside the standard published one, each labelled: the receiver's summary now also counts each CGM
  day's readings by whole mg/dL (glucose_dist), which the server turns into the day's shares in that range and never
  sends to the page. The Overview's home tiles say it in words. The visit summary and share links offer "Your targets
  for home readings" when one is entered, unticked. Sanguity never suggests a target; with none entered nothing changes.
- **Install templates on backups** (#218): the TrueNAS, Unraid and CasaOS templates now say Sanguity writes its
  backups to the backups folder itself, on the schedule set under Admin → Backups (or with
  `python -m server.manage backup`), and to copy them off the machine too.
- **A visit summary draft per person** (#219): the questions typed for the visit summary are each person's own
  draft for the profile, so one person's never replaces another's (a viewer's an owner's, say); it goes when their
  access to the profile does. Each profile's shared draft moves once, at the upgrade, to whoever kept it last and,
  unless that was a viewer, to the profile's owners and editors (schema step 31, `summary_drafts`).
- **Picked lab names cleared at sign-out** (#220): signing out, or reaching the sign-in page, takes the lab names
  picked on Labs out of what the browser keeps of each profile's view; the period, tab and kinds stay as they were.
- **HTML records can't move their tab** (#221): an HTML record (a portal message, a Health Link's attachment) opened
  with Open in new tab is sandboxed as it is in the records panel, so a refresh in it can't send the tab elsewhere.
  PDFs and pictures open as before.
- **The watch receiver refuses unsigned uploads at once** (#222): an upload with neither a signature nor the
  profile's secret is refused before any of it is read, and so is a wrong secret; after 10 bad signatures or secrets
  in 15 minutes, an address waits (from 30 seconds, doubling, at most 15 minutes) before its next signed upload is
  read. Health Auto Export with the right secret is never held up; a signing app (Life Dashboard) waits only if
  its own address sent the bad ones.
- **Journal: symptom groups, photos, where on the body, mood** (#161): your own named sets of symptoms ("Migraine
  day": headache, nausea, light sensitivity), made on the journal's card and logged in one go, each symptom its own
  entry with its own severity. A symptom or side effect can say where on the body: tap regions of a front and back
  outline (one keyboard stop each, arrow keys and Space) or tick them in a list. The journal's card shows where
  symptoms have been in the timeline's dates as a body map with each place's count written in it, or as a table; a
  place opens its entries. Photos can be attached to a note, symptom or side effect (JPEG, PNG or WebP, up to six,
  20 MB each by `JOURNAL_PHOTO_MAX_MB`): before they're kept their GPS location, camera details, times and other
  metadata are taken out (the orientation and colour profile stay), and the form says what was taken out. They're
  sealed like documents, shown only to people who can view the profile, deleted with their entry, in Export
  everything (`journal/photos/`) and backups, and in a share link only when "Photos in the journal" is ticked. A
  day's mood and energy (0–10 each) is a fourth kind of entry, in its own Mood & energy lane on the timeline and its
  own row under the Labs charts. Schema step 32 adds the `journal_photos` table.
- Export as FHIR (#205): Sharing → Export everything offers a second format, FHIR R4, a standard bundle other health
  apps can read, with a choice of what to include and a note of what a bundle has no place for (the journal, settings,
  workouts, out-of-pocket payments, the activity log). Labs and vitals as Observations with each result's own range
  and flag, visits and stays as Encounters, upcoming visits as Appointments, conditions, allergies, medications and
  fills, immunizations, procedures, imaging, documents (their files beside the bundle in the zip), messages and claims
  (ExplanationOfBenefit); home readings with the Patient as performer and the phone's device, blood pressure as one
  Observation with two components, CGM days as daily summaries, ECGs with the device's classification and the
  waveform; the birth date on the Patient and the sex used for reference ranges as HL7's sex-parameter-for-clinical-use
  extension, never as gender; heights; cycle records only when ticked. Ids are stable; the bundle is written as it's
  sent. Sanguity's FHIR importer reads it back into the same records (home readings, the phone's measures and ECGs
  into the watch data, conversations, a statement's prescriber, a visit's note, values with their precision kept),
  checked over the demo and every FHIR fixture, and every bundle against HL7's FHIR R4 JSON schema
  ([docs/fhir-export.md](docs/fhir-export.md)).
- **Medication reminders through the calendar feed** (#162): owners and editors set reminders on a current
  medication's details (Timeline → Medications): times of day, which days, from and until. The calendar feed lists each
  time as a repeating event in the time zone it was set in (the person's own, Settings → Dates and times), so 8:00
  stays 8:00 when the clocks change; events say only "Medication" unless the feed is set to full details (then the
  medication's name and its instructions as the records list them). A medication that stops in the records ends its
  reminders that day, and its details say so; each reminder can be turned off or removed, and a feed can leave them
  out ("Medication reminders" on Sharing → Calendar feed). Medications typed in work the same; reminders are kept when
  imports are undone, and encrypted.
- **A medication log** (#235): owners and editors log a dose as taken, taken late or skipped, with its time and a
  note, from the medication's details or from the Overview's "Today's medication doses" (a row for each of the day's
  reminder times when #162's reminders are set, else one per current medication; one click logs it now), and correct
  or remove it. Doses show as marks on the medication's span on the Timeline (● taken, ◆ taken late, ○ skipped), as a
  row under the Labs charts when "Doses logged" is ticked, and counted per week of what was logged ("12 of 14 logged
  doses taken"), never of what was expected. From an iPhone, Apple Health's Medications doses (iOS 26) come through
  Health Auto Export's medications automation, read by the watch receiver; Health Connect has no dose events, so from
  Android they're typed only. Encrypted, the profile's own (kept when imports are undone), in Export everything, and
  in the visit summary and share links only when "Medication log" is ticked.
- **Start from a condition** (#186): Settings → Dashboard has a picker of conditions (type 2 diabetes, chronic kidney
  disease, high blood pressure, heart failure, thyroid disease, high cholesterol, liver disease, anemia and cancer
  during treatment), searchable by name or synonym and grouped by body system. Picking one or more previews the
  key-lab tiles of the labs commonly followed for them, interleaved most important first, and their home readings,
  naming and linking each condition's published guideline; labs with no results in the profile are named, never
  suggested. **Fill these in** adds to or replaces the tiles, and can save a Labs view per condition and tick the
  visit summary's measures at first (a new setting, Settings → Visit summary); each is saved as usual, and Discard
  changes and Reset to defaults undo it. A condition the problem list names is offered, never from an allergy; a
  child's profile leaves adult measures out. The definitions are `condition-presets.json`, checked by
  `tests/test_condition_presets.py`, each awaiting a clinician's review; `docs/condition-presets.md` says how to add one.
- **A record's details load when it's opened** (#217): the records page no longer reads every record's details (a
  result's values, a claim's lines, a message, a letter) with the records. The drawer asks for them when it opens one
  (`GET /api/profiles/{id}/details?ids=`, a lab day's results in one request, the same access as the records and
  never a share link's) and keeps them while the page is open, in the chosen units. The records still bring what
  lists, counts and search need: a lab day's results and what the Overview lists of an immunization. With ten years
  of records the page's data is 2.11 MB instead of 3.51 MB (256 KB instead of 443 KB as sent), and its budget is
  lowered to match. The visit summary, share links and both exports read every record's details on the server, as
  before. The offline copy keeps the details of the records opened on that device, as long as the records stay the
  same; one not opened before says so offline.
- **"What is this test?"** (#163): beside a lab on Labs (its chart's header and the list of labs), the heatmap (its
  table, and a ? beside each name in the grid), the Overview's lab tiles and the drawer's results, a link to a
  plain-language page about the test itself: what it measures and why it's done, never what a result means. The pages
  are a small bundled table, `lab-test-pages.json` (MedlinePlus's lab test pages first, each address checked by
  hand), chosen by the series' LOINC code, else its name; a lab with no page has no link. A link is the page's own
  address and nothing else (no value, date or anything about the person), opens a new tab with no referrer and says
  so; the server contacts nothing, so Outside connections are unchanged. `tests/test_lab_test_pages.py` checks the
  table (https on an allowed host, each lab once, the demo's and the starter conditions' labs covered); CONTRIBUTING.md
  says how to add a page.
- **A fuller list of conditions** (#187): Start from a condition now offers 79, in 11 groups (diabetes, thyroid,
  hormones and metabolism; heart; kidneys; liver and digestion; blood; cancer; joints, lupus and vasculitis;
  infections; brain and mental health; pregnancy and hormone therapy; medicines with regular blood tests), among them
  type 1 diabetes, gestational diabetes, atrial fibrillation, dialysis, kidney transplant, hepatitis B and C, Crohn's,
  sickle cell disease, myeloma, PSA, CEA and CA-125 follow-up, lupus, HIV, pregnancy, and lithium, clozapine,
  warfarin and methotrexate monitoring (what's commonly monitored, never a dose). Each cites its own published source,
  with its labs by LOINC code and synonyms for the search; a child's profile also leaves PSA out. The search ignores
  accents and apostrophes and matches a group's name; with two or more conditions chosen, each previewed tile and
  each lab with no results says which it's from, and each condition's own list is behind "Its list". Thyroid disease
  gains hypothyroidism and hyperthyroidism of their own, and liver disease is now named fatty liver disease (MASLD)
  for its source. `docs/condition-presets.md` lists the conditions left out (osteoporosis, breast cancer follow-up,
  COPD and asthma, long COVID, menopause and others) and why.
- **Chart activity isn't a visit** (#236): encounters a portal lists that weren't appointments (chart reviews and
  result checks, phone calls, care management, faxes, refills, documentation, orders-only encounters) are their own
  Timeline category, Chart activity, and no longer counted as visits on the Overview, the visit summary or share
  links; the drawer says the portal recorded them as encounters. A visit titled by its billing code's description
  ("PR OFFICE/OUTPATIENT ESTABLISHED HIGH MDM 40 MIN") gets a plain name ("Office visit", "Video visit", "Hospital
  visit"...), with the description kept in its details as "Billed as". Appointment reminders are always appointment
  messages, without the message's own date in the title. This happens as the records load, so records imported
  before are fixed without a re-import, and corrections made before still apply.
- **Change category, and similar entries** (#237): an entry's drawer has **Change category**, moving it between
  visits, chart activity, procedures, imaging, reports, messages, letters and documents (not lab results, claims,
  medications or hospital stays); like the other corrections it's kept through re-imports and can be undone. A change
  of category or a rename offers the other entries from the same source with the same title, all ticked, to change
  at once, and one Undo takes them all back. **Keep doing this for new imports** saves a rule, listed under Sources →
  Import history with how many entries it moves, so the next sync or upload from that source arrives sorted; an
  entry moved on its own stays where it was put. Schema version 34 (the corrections table made again to take them).
- **The top bar's menus fit a phone** (#244): on a screen 700 px wide or narrower, Add and your own menu open across
  the screen under the top bar, 8 px in from each side, instead of from their buttons' right edge, which put them
  partly off the screen at 390 px and narrower (Settings and Log out cut off on the records page).
- **The Timeline's row style stays on the Timeline** (#246): rows of buttons on Sources, Sharing, Settings, Account
  and Admin no longer have a line under them, an inset or a hover highlight borrowed from the Timeline's list, and
  what's typed into a field is no longer in its label's semibold.
- **Small display fixes** (#247): the hidden "Skip to content" link no longer casts a shadow at the top-left of
  every page; the Timeline's month headings stick just under the top bar instead of behind it; links are in the
  accent colour everywhere, never the browser's blue or purple; and Find a setting with no match says so, with a
  button to clear the search.
- **No more "null" where a part is left out** (#245): a workout without heart rate showed "nullnull" in its drawer, a
  hospital stay and a medication typed in "null", and so did each form under Sources → Type records in without a hint,
  Admin's connected-source rows and their test, a backup's check, the period menu without other milestones, the
  journal's body map with no places, and on Settings a setting without help text and the saved views once there are
  some. They're left out now.
- **Wording and dates** (#248): "Reading the records…" no longer shows a garbled character, and a test fails on any
  file of the app that isn't UTF-8. The drawer's buttons name the Labs tab by its name ("Show this day in Labs",
  "Labs during this stay"), and sharing with an account that doesn't exist says an admin creates it under Admin →
  Accounts. A lab result's Collected and Resulted dates, a claim's services and the Costs claims table are written in
  the person's date format, not as "2026-11-02".
- **Role and account changes that are hard to take back ask first** (#249): on Sharing → People, making someone an
  owner, taking owner away from someone, and changing your own role (saying what you'd no longer be able to do) ask
  in the app's dialog; another person's editor/viewer change stays instant. On Admin → Accounts, Disable, Make admin,
  Remove admin and Reset password ask first, naming the account and saying what happens, before any fresh check;
  Enable doesn't. Cancel puts things back and sends nothing.
- **Chart marks that aren't colour alone** (#250): the Costs running totals' end labels are in ink, each after a
  short line in its colour (the orange and green text was under 4.5:1); a lab day on the Timeline with a result out
  of range has a red ▲ over it instead of a 2 px red dot; on the Labs charts a procedure is a ● and imaging a ■, no
  longer the ▼ that means below range, with both in the legend while they're shown.
- **Eight colours for the kinds of record, a shape for each kind on the charts** (#301): there were eleven, more than
  a palette can keep apart (ECG brown and visit green 1.6 apart for deuteranopia, the journal's teal and the ECG's
  brown reading as grey, three out of the lightness band in dark). Now eight, run through the palette checks in light
  and dark (`tests/test_palette.py`): visits, labs, imaging, procedures, reports, messages, the journal (plum, was
  teal) and cycle tracking (orchid in light, rose in dark, was crimson beside the out-of-range red); chart activity,
  immunizations, letters and ECGs are in neutral ink with their icons, as the watch's are. The chips, the Timeline's
  lanes, the list and the drawer still match. On and under the Labs charts each kind has a shape of its own: a
  procedure a plus (was ●, a result's shape), imaging a square, a symptom a star, a side effect a hexagon (was ◆, a
  flagged result's), a note a bar (was ■, imaging's), an ovulation test a ring, cervical mucus a cross and spotting a
  drop; the heatmap's procedures are a plus too. The Legend lists only what the charts draw in the dates shown
  (Journal and Mood were listed with none). Body and activity and Costs no longer borrow the kinds' colours (body fat
  was imaging's orange, lean mass procedures' green, money orange and green): a measure is one teal of its own, a
  second series beside it ink.
- **New share link opens on the first click** (#306): clicked before the share-links panel had loaded its list,
  it did nothing (the form is built from the sections and labs that come with the list); it waits for them now.
- **Chart labels you can read on a phone** (#312): a milestone's label on the Timeline, the Labs charts and Body and
  activity stays inside the chart at both edges, ending in "…" when there isn't room ("tart · End of treatment" was
  all that showed at 375 px), with the full names and dates on hover and, on the Labs and Body and activity charts,
  in what a screen reader says. On the Labs charts a procedure is named only where no other ● or ■ falls on its name
  ("●●■ph node biopsy"); a mark left unnamed keeps its tooltip and still opens its drawer.
- **One copy of the colours, and the stylesheet in layers** (#251): the colour tokens, light and dark, are in
  `www/css/tokens.css`, which every page loads; sign-in and setup no longer keep copies of their own, whose card edge
  was a shade darker (`--ring` .12 there, .10 in the app). `app.css` is in cascade layers (reset, tokens, base,
  components, pages, utilities), and one rule rings whatever has keyboard focus in the accent, replacing ten that
  repeated it; elements that had the browser's own ring have the accent one now. Nothing else looks different.
- **A check that keeps the styles on the tokens** (#252): `tests/test_css_tokens.py`, run in CI, fails when a
  stylesheet or a page's own styles gain a colour written out instead of a token, or a new px font size, corner radius
  or shadow, or when a script sets one more inline style; today's counts are the most allowed, and it asks for a lower
  number when one goes down.
- **The style check has no way round it** (#307): it reads stylesheets, pages and scripts in subfolders of `www/` too,
  and counts a page's `style="..."` attributes and the colours in them and in its `fill`/`stroke` attributes, a colour
  written in a script's string (`el("svg:rect", {fill: "#f00"})`; not an id or a fragment such as `$("#add")`),
  `"style":`, `setAttribute("style", ...)`, `Object.assign(x.style, ...)` and `x.style[k] = ...`. A number format's
  `{style: "currency"}` no longer counts as a style, so those files' allowances are one lower. A failure gives each
  line and value, and the token a colour matches.
- **The style check's last blind spots** (#321): it counts `x.style = "..."`, a named colour chosen by a ternary or a
  default (`fill: on ? "red" : "blue"`), one in markup written in a string (`'<rect fill="red"/>'`), and the strings
  after `a++ / 2`, which it had taken for a regex; "Issue #252" in a sentence is no longer a colour. The focus-ring
  check reads subfolders and catches `:is(button,input):focus-visible` and `body :focus-visible`. What it still can't
  see is listed in its docstring. The Labs procedure-name check in `tests/browser_check.py` now needs at least one name
  at 1400 px, so it fails if the names are gone. Every count is unchanged.
- **Require two-factor says why right beside it** (#323): its replies (why it stays off, and that it's on or off) appear
  right under the checkbox, not below the account form, where a phone on its side didn't show them.
- **The visit summary preview fits a phone** (#324): its tables' cells wrap on a phone, so a date beside a long test
  name isn't cut at the card's edge.
- **Import history names who typed records in** (#325): it said "command line"; the import now keeps the account that
  typed it in, and one typed in before this shows no name. Schema version 35 (`imports.created_by`).
- **Rows of buttons have room under them again** (#309): since #246, Admin → Backups' "Back up now" sat on the
  Schedule heading and its Save on "Check a backup", and Sharing's summary buttons and activity filters touched what
  followed. Every row of buttons on Sources, Sharing, Settings, Account and Admin is 8 px from what's above and below it.
- **Short screens: headings and menus follow the top bar that scrolls away** (#308): under 500 px tall (a phone on
  its side, a large zoom) the top bar scrolls with the page, but the Timeline's month headings still stuck its height
  down the screen, with rows showing above them, and on a phone Add and your menu opened that far down, under a bar
  that had scrolled up. There the headings (and Settings' sidebar) stick at the top, and the menus open right under
  the bar wherever it is.
- **The page's title is readable on the narrowest phones** (#315): at 320 px the top bar's title had about 23 px
  beside the brand and the menus, so Settings read "S." and Getting started "G. / s.". At 400 px and narrower it's on
  the second row, under the brand, with the profile picker beside it where there is one.
- **Add and your menu stay together in the top bar** (#319): on the records pages between 376 and 451 px wide, Add
  stayed on the first row and your menu dropped onto a second row by itself. The two are one group now, side by side on
  the first row when there's room, else together on the next. Under 500 px tall, where the page scrolls, a phone's menus
  are as tall as their items: at 320×180 (1280×720 zoomed to 400%) each had been a box about one item tall.
- **Tables on a phone say what each value is** (#320): at 640 px and narrower the tables on Account, Admin, Sharing,
  the visit summary's preview and a share link's page hide their column headings, which left values such as "off" and
  "10" (Admin → Accounts) or a device's two dates on their own. Each value now has its column's name above it, set from
  the headings for every such table at once; a row's buttons and empty cells have none, and the tables that keep their
  headings on a phone (a backup's counts, the phone's and watch's measures) are unchanged. A screen reader hears the
  name once: the hidden headings are hidden from it too.
- **Sign-in and setup get the app's focus ring** (#310): Sign in, Sign in with a passkey and Create account had the
  browser's thin black or white ring. The reset and the one focus ring moved from `app.css` to a small
  `www/css/base.css` that every page loads after the tokens, sign-in and setup too, so their buttons and fields are
  ringed in the accent, 2 px out, like the app's; their own copies of the box-sizing reset and of a field's ring are
  gone. `tests/test_css_tokens.py` fails if a stylesheet or a page rings focus again for every element.
- **The last dates written as stored** (#311): Admin → Provider directory's "read" date, the provider finder's, a
  typed-in record's or lab result's check as you type, a connection's "from" date (on Sources and in the activity log)
  and the time offline records were loaded (the offline banner and Account) are in the person's date format, not as
  "2026-11-15".
- **No more "My records's records"** (#313): messages that put "'s" after a profile's name say it another way: "They'll
  stop seeing the records in My records" (Sharing → People → Remove), "Only the owners of …" on Sharing, "This gives you
  access to the records in …" (Admin), "Kept: the records in …" (Account) and "… has records now" (the guide).
- **Confirmations, continued** (#314): Make owner's question starts on Cancel, in red, as Make admin's does. Changing
  your own role is asked only when another owner's account is enabled, as the server counts owners; with only a
  disabled co-owner the server's refusal is said instead, and owners see "(account disabled)" beside such an account
  in People (the members list gives owners whose account is disabled). What you'd lose now includes turning cycle
  tracking on or off and deleting what it kept. Admin → Accounts asks before requiring two-factor sign-in for
  everyone, saying how many accounts have no second factor yet; turning it off stays instant.
- **Import history's dates, and only a typed record's own** (#317): an import's span of dates under Import history is
  in the person's date format ("2 Jan 2024 to 3 Nov 2025"), as in the import preview. The line under a typed-in record
  writes only the record's own dates that way, which the server now sends apart (`summary_parts`); a file's name or a
  title with a date in it ("scan-2026-11-02.pdf") stays as typed.
- **Requiring two-factor sign-in when you have none yourself** (#318): Admin → Accounts asked first and then the
  server refused it. It isn't asked now: it says at once to turn on two-factor sign-in or add a passkey for your own
  account, with a link to Account → Sign-in & security, and the box stays unticked. With a second factor of your own,
  the question names how many other accounts have none.
- **A type scale** (#255): seven sizes (11.5 to 28 px) and four weights, in `tokens.css`, are every size and weight in
  the app's stylesheets and on sign-in and setup, which had 19 sizes and 7 weights. Text that was 13 px is 14, as is
  the line under a card's title that says what to do (12 px grey before); the tiles' values are 28 px. Page and
  section titles and the headline values are in the display serif; values, tables, chart labels and the drawer's facts
  have tabular figures. Each records tab has a heading of its own (hidden: the tab names it) over its sections.
- **Spacing, corners, elevation and motion scales** (#256): spacing on a 4-point scale (4 to 48 px), so what belongs
  together is 12 px apart or less, cards 24 px apart with 16 px inside, and the page's edges 24 px; three corner radii
  and a pill instead of 19 radii; two elevations (a hairline, and menus, tooltips, the drawer and dialogs) instead of
  15 shadows. Tiles inside a card are tinted instead of bordered. What you point at eases into its hover look and a
  menu fades in (120 ms), the drawer slides in 200 ms; none of it moves when the system asks for less motion. On
  Admin → Connected sources the vendor list no longer makes the page wider than a 320 px screen.
- **The app's own fonts** (#253): Inter for the interface and Source Serif 4 for titles (#255), both variable, served from
  `www/fonts/` with their licences (SIL OFL 1.1) instead of whatever `system-ui` is (DejaVu Sans on Linux, where the
  app's 550 and 650 weights fell to 400 or 700). Latin and Latin Extended only, each loaded when a page needs it. Text
  shows at once in Arial or Times New Roman resized to match, so nothing moves when the font arrives. Nothing is
  fetched from anyone else (the CSP is unchanged), the browser keeps the fonts for a year and the service worker keeps
  them for offline use (its copy is `sanguity-shell-v3` now). Code and addresses are in one monospace stack.
  `tests/test_performance.py` has a budget for the static files (`static_bytes`: stylesheets, fonts and icons, 365 KB
  of 390 KB, measured with all of this release's stylesheets).
- **Source Serif is a third of the size, and pages paint sooner on a slow connection** (#328): the serif has its
  weight axis only, without the optical size axis, so its Latin file is 51 KB instead of 122 KB (titles are 15.5 to
  28 px). No page preloads a font any more: on a slow connection Inter's preload shared the bandwidth with the
  stylesheets and held up the first paint by 0.15 to 0.3 s. On a cold load at 1.6 Mbps the sign-in, records and
  Settings pages paint within 40 ms of when they did before the fonts, and the serif arrives 0.4 s sooner on the
  records page and 0.7 s sooner on Settings (docs/performance.md has the numbers).
- **Nothing jumps when the fonts arrive** (#329): the stand-in fonts shown until Inter and Source Serif have loaded are
  sized to them weight by weight, measured on the app's own text, so tiles and cards keep their height when the font
  swaps in (the Overview's tiles grew 18 px, a Settings card 37 px); on a phone, a line that ends within a pixel of
  its box can still wrap differently. Text is laid out at its exact size on Linux too
  (`text-rendering: geometricPrecision`), as on a Mac, which is what makes the sizes hold at 12.5 and 14 px.
- **Icons instead of Unicode symbols** (#257): the ✕, ✓, ✎, ⋯, ⚠, ⇔, ↗, ⠿, carets, arrows, + and the "?" of "What is
  this test?" are Lucide's icons now, drawn in the text's colour from one 2.4 KB SVG sprite (`www/icons/sprite.svg`, 16
  icons, ISC licence beside it; `tools/build_sprite.py` rebuilds it from a list of names), instead of whichever font had
  the character, at uneven sizes and heights. The drawer's ⇔ is two chevrons, apart for wider and together for
  narrower. ▲ and ▼ stay text, the out-of-range marks, as do ◆, ●, ○ and ■ in charts and their legends, and arrows in
  a sentence ("Sources → Upload"). Each icon is hidden from screen readers in a named button or link, or labelled (a
  warning says "Warning:"); they follow the theme and forced colours. The service worker keeps the sprite
  (`sanguity-shell-v4`), and `static_bytes` is 372 KB of 390 KB.
- **Warm, calm colours, light and dark from one set** (#254): warm neutrals (a white card on a warm page in light,
  so cards stand off it; each step lighter in dark), a navy accent for controls, links and the focus ring only (the
  lab data's blue stays apart; an Overview sparkline's last point is in it now, not the accent), red for out of range
  or wrong and green for in range. Each colour token is declared once as a `light-dark()` pair, instead of the dark
  theme written twice; a chosen theme still wins over the system's. Every text colour is 4.5:1 or more and a field's
  edge and the focus ring 3:1 or more on every surface they're on, in both themes: `tools/contrast.py` measures them
  and docs/accessibility.md has the table. The browser's bar and the home-screen icons follow the new page colour.
  The kinds of record keep their colours.
- **Charts no longer draw in the accent** (#334): milestones' dashed rules and labels were navy, the colour of links
  and controls, and so was an ECG trace's cursor. A milestone is a near-black (near-white in dark) neutral now
  (`--milestone`), darker than an event's dotted grey, and every chart's cursor, the Labs and Body and activity
  crosshair and the ECG's, is one grey (`--cursor`), lighter than the trace it crosses. Both are in the contrast table;
  `tokens.css` lists which colours are for controls and which for data.
- **The style check watches spacing, weights and durations** (#333): `tests/test_css_tokens.py` also counts px
  padding, margin and gap outside the spacing tokens (a nudge of 3 px or less is fine), numeric font weights, and
  transition and animation times, in stylesheets, pages and the styles scripts set, so a 7 px margin, a
  `font-weight: 550` or a `transition: .3s` fails it. The scripts' own off-scale spacing (Costs' legends, claims
  toolbar and paid-amount buttons, the Overview's insurance figures, Body and activity's legends and sections) is on
  the scale now, in classes; its hints name the type, radius, elevation, spacing and motion tokens.
- **Tiles' change lines wrap evenly, and their sparklines line up** (#330): in Inter at the new sizes a tile's change
  line wrapped to leave "2026" or "period" alone on a line, and the tiles that wrapped grew, so a row's sparklines
  were at different heights. A date stays on one line, the lines are balanced (on the Overview, Body and activity and
  Costs), and a tile's sparkline sits at its foot, so every sparkline in a row starts at the same height.
- **One h1 per page, and the Overview's cards under their sections** (#331): the brand in the top bar was a heading on
  every page, a second h1 beside the page's own; it's a paragraph now and looks the same. Sources and Admin have a
  title of their own, the group shown, as Settings, Sharing and Account do; the shared page's, the moved pages' and
  the connecting page's titles are h1s. The Overview's cards are h3s: the out-of-range card under Key labs, the
  others under sections a screen reader hears ("Your record", "Recent and upcoming"). Settings' "Preview" heading is
  at the scale's weight.
- **Sign-in and setup fields look like the app's** (#332): on the warm page colour they read as grey, nearly disabled
  boxes on a white card. They have the app's field look now: the raised surface, the small corner and the field edge,
  the same as a field on Account in light and dark.
- **Every table that scrolls can be reached by keyboard** (#335): at 320 px Costs' HSA and FSA by year table scrolled
  sideways but couldn't take focus, so its hidden columns couldn't be reached without a mouse. Every table's scrolling
  box (Costs' four, the heatmap's table, the drawer's results and services billed, a medication's listings and fills)
  takes focus now and is named, as the charts' tables already were.
- **Small text stays crisp** (#338): exact text layout (#329) applies only to tiles and stats, whose rows must not change
  height when the web font arrives; everywhere else the default rendering, which on Linux keeps small regular text sharp.
- **Dates kept together, and only dates** (#339): in the year-month-day format a tile's change line no longer keeps
  "03 since 2026" together; "as of" is kept whole, with the line free to break before its date.
- **Milestones and cursors in forced colours** (#341): against a contrast theme opposite to the app's, they're drawn in
  the system's colours, not faintly in the app's.
- **A table that doesn't scroll is no tab stop** (#340): since #335 every table's box was a tab stop and a region
  landmark whether or not it scrolled, so at 1400 px Costs' HSA and FSA, Prescriptions and Claims were extra stops
  with nothing hidden. A table's box is a named region in the Tab order only while it scrolls, sideways or down, and
  changes as the window or its rows do; the shared page's tables and the share links' list work the same way.
- **Long words and wide figures fit a phone** (#342): opening a document was logged under its stored file's name, a
  32-character hex word that pushed Sharing → Activity out of its card at 375 px and made the page scroll sideways at
  320, as a long IPv6 address did. A document opened is logged under its record's title now ("opened the document
  “PET/CT end of treatment (PDF)”"); older entries keep their file names, and an activity log's entry and address
  wrap, as an account page's table cells do on a phone. The Overview's insurance figures wrap to a second line when
  one is too wide for a third of the card, as "4 772 $US" is in a French browser at 320 px.
- **Dates in more languages kept together** (#345): longer short month names (Finnish "marras", Hungarian "szept.",
  Catalan "ag.") and a point after the day ("18. Aug. 2026").
- **Chart text in forced colours** (#346): event labels, lane labels, medication names and axis text are drawn in the
  system's text colour, like milestones (#341).
- **A table box that doesn't scroll has no name** (#347): it's named only while it scrolls and is a region.
- **One button** (#258): every button is one component in three sizes, 24, 32 and 40 px tall (44 px on a phone or a
  touch screen), and four looks: the default, primary (filled in the accent), danger (filled in red) and quiet. It eases
  into its hover look, darkens a little while pressed, shows the accent's tint and bar when it's a pressed toggle, and
  fades when disabled. The seven copies of a primary button and the per-page sizes (buttons were 25 to 34 px tall)
  are gone; a primary button is filled on every page now, the top bar's and the drawer's buttons are the same
  button, and sign-in's and setup's are the large size.
- **One field, a switch, and the pick-one and on/off controls in one place** (#259): text fields, selects and
  textareas share one look on every page (the raised surface, the field's edge, the small corner, 32 px tall, 44 px on
  a phone) instead of six, with radii of 8 or 9 px and heights from 30 to 41 px; sign-in's and setup's are the large
  size. A setting that's simply on or off is a switch now (a checkbox a screen reader calls a switch, toggled with
  Space): Settings' tabs, Require two-factor sign-in for everyone, Offline records, the calendar feed's lab draws and
  medication reminders, a connection's Fetch automatically and the connection defaults on Admin. A milestone's
  Primary is a radio button, one across the milestones. The time zone is a field you type into to search the zones
  ("los angeles" finds America/Los Angeles); one that isn't on the list says so and isn't saved. Checkboxes and
  radios are in the accent everywhere. The segmented controls and chips (#193) are 32 px tall (Chart | Table 24),
  44 on a phone.
- **One card and one summary tile for every tab** (#260): the Overview's key labs, home readings, Watch & scale and
  insurance figures, Body and activity's figures, the Timeline's counts and Costs' figures are one tile now: its label,
  then the value in the display serif with its unit, then its change line or note, and a sparkline at its foot. Costs'
  and the Timeline's figures had their value above a grey label, and the Overview's insurance figures were a design of
  their own. A tile inside a card is tinted, with no second edge; one on the page has the card's edge. The card and
  the tile are each one rule set; their change lines still wrap evenly with dates kept whole (#330), and their text
  keeps its height when the fonts arrive (#338).
- **Menus and tooltips on the browser's popovers** (#261): the top bar's Add and your menu, the records bar's More…
  periods, the Timeline's kind menus and Settings' row menus are one menu (`SgNav.menu`), a `popover` the browser
  opens over the page and closes on a click elsewhere or on Escape, instead of four copies of that code. Each opens
  under its button by CSS anchor positioning, turning to the other side or upwards where it wouldn't fit, and fades
  in; the keys, focus and phone layouts are as before. Tooltips that carry meaning (an icon button's name, a lab's
  name in the records or cut short, a value's range or date, a claim type's figures) are the app's own instead of a
  `title`: shown on hover and on keyboard focus, above or below what they're about, never over it, kept while the
  pointer is on them, and put away by Escape (WCAG 1.4.13). A `title` stays only for a hint beside a name that says
  it all, on disabled controls and on frames; the drawer's wider-panel button and the shared page's light/dark
  button have names of their own.
- **One dialog, three ways: centred, a side panel and a sheet** (#262): the app's dialog (`ask()`) and the records'
  drawer are one `<dialog>` component (`openDialog` in `util.js`). The drawer is a side panel beside the records as
  before, other records opening in it while it stays open; where it covers the whole page it's a modal dialog, so the
  browser keeps Tab and a screen reader in it instead of the drawer's own code. On a phone it's a bottom sheet with a
  grab handle: swiped down by the handle or its title, it closes (its close button and Escape still do). Escape in a dialog asked
  from the drawer no longer closes the drawer too, and what the app says (the status line) is heard while a dialog
  is open.
- **Toasts, and Undo instead of asking** (#263): what has just happened is said at the foot of the screen, with what
  can be done about it, instead of only in a line that could be out of sight: Settings' saves ("Saved “Key labs”." ·
  Undo, which puts back what each setting was), an import that finished ("Imported 45 lab results in 12 tests." ·
  Open Labs · Undo, Import history's undo at once), records typed in, and removals that can be put back, which no
  longer ask first: a saved Labs view, a target for home readings and a height in About this person. A toast stays
  at least 10 seconds and waits while the pointer is on it or focus is in it; Alt+N goes to it, Escape or its ✕
  puts it away; up to three show at once. It's said once, in a live region named Notifications. What can't be undone
  or touches security (passkeys, sign-in, sharing, cycle data, a dose or reminder removed) still asks first.
- **Undo puts back only what it took away** (#359): a Labs view's Undo saved the whole list as it was when the view
  was deleted, so undoing two deletes in turn deleted the first again, and undoing one after making another view the
  default took that default away. It now puts the one view back into the views as they are, in its place, keeping
  today's default. Settings' Undo puts a setting back only if it still holds what that save wrote (one changed since is
  left as it is, and said to be), and no longer redraws a section with changes not saved: they're kept.
- **An import's Undo asks first** (#360): the Undo on an import's toast, and on records typed in, removed the import at
  one tap, though it can't be reversed (and typed records' form is cleared by then). It's "Undo…" now and asks in
  Import history's words; Keep it leaves the import and the toast. The typed records' Open Labs charts the labs just
  typed, as the line's link does, instead of opening Labs without them.
- **Focus comes back from a toast** (#361): pressing a toast's Undo disabled it while it ran, so focus fell to the page
  (also inside the drawer), and a fourth toast sending away a focused one dropped focus too. Focus that went into a
  toast now goes back where it came from however the toast goes, and stays on the button while it runs. Deleting a
  Labs view leaves focus on the view picker, not nowhere. Alt+N is no longer taken while typing in a field, where
  Option+N on a Mac types ñ, ã or õ.
- **Toasts over nothing you're working on** (#362): toasts drew over an open dialog, so at 568×320 "Delete all cycle
  data?"'s buttons were under one, and over the page's foot, so at 375 px Tab could put focus wholly under one. In a
  dialog, or the drawer, they're now in its flow at its foot, under its buttons and content; over the page, what takes
  focus is scrolled clear of them and the page's foot can scroll up above them. Between 701 and about 1,076 px (and
  with the wider panel) they covered the drawer beside the page; they're in the drawer now. A toast with an Undo stays
  until it's used or put away: on a touch screen nothing could keep one before.
- **A filled button held down keeps its colour** (#350): with Space held on a primary or danger button, or the mouse
  pressed on one and dragged off it, it turned the default button's pale grey under its white label; it keeps its
  accent or red now and only darkens.
- **Tiles keep their figures inside and in line** (#351): on a phone the Overview's insurance figures could run under
  the next tile ("$159,764" at 320 and 375 px); the row wraps instead, as before #260. And in a row of tiles a label
  that wraps (the Timeline's "Imaging, procedures & reports", Costs' "Claim shares with no payment", a key lab's long
  name) no longer pushes its own value below the others: the tiles in a row share their rows, so the values sit on
  one line.
- **A button beside a field is as tall as the field** (#352): Share on Sharing → People, Rename, Clear in About this
  person, the visit summary's Add, a new share link's Copy, and Settings → Dashboard's Add and a lab name's Remove were
  the small 24 px button beside a 32 px field; they're the default size now. The small size stays for buttons in
  dense rows of text.
- **The last controls on the shared components** (#353): Body and activity's "Shade hospital stays", "Show lab glucose
  results alongside" and "Show the WHO's categories for adults", and Costs' "Denied only", are toggle chips instead of
  bare checkboxes; the visit summary's picked labs are action chips; the journal's photos and a typed-in record's file
  are chosen with a button instead of the browser's "Choose Files"; a Labs chart's ✕, the ✎ beside a name and
  Settings' drag handle are the quiet small button, 44 px on a phone like every other; a Labs chart is a card, its
  corner and inset the lab list's on a phone; and a milestone's Primary is a radio of the usual size, named with its
  milestone ("Primary Diagnosis").
- **Icons for the sidebars, the kinds of record and the top bar's menus** (#354): each link of the Settings, Sources,
  Sharing, Account and Admin sidebars, each item of the Add menu and of your menu (Dark mode and Light mode alike),
  and each kind of record have a Lucide icon before their words, hidden from screen readers. A kind's icon is its key
  on the Timeline, in its lane's colour: on its chip (grey while it's hidden) and on each of its rows in the list, in
  place of the coloured dash; one map in `core.js` (`KIND_ICON`) gives every kind its icon. The sprite holds 57 icons,
  10.5 KB, and the service worker keeps the new sprite (`sanguity-shell-v5`).
- **Icons' leftovers** (#355): Settings → Display's theme help names Dark mode and Light mode in your menu, not a "◐
  button" that's gone, and the README says "the pencil" for rename. The Labs legends for the journal, doses and cycle
  tracking keep each mark with its words (● symptom, ◆ taken late, ○ ovulation test) where a phone wraps them. In the
  drawer's results the ? and ✎ beside a name sit on its line, the ? no longer 3 px low, and stay clear of the name
  above when it wraps. A lab in the Labs list with no latest value would have shown "text"; it shows nothing.
- **The last removals asked by hand** (#363): a symptom group is deleted at once, a toast's Undo putting it back
  where it was (the entries logged with it stay either way), as a saved Labs view is. Deleting a journal entry, which
  can't be undone, and Import history's Undo ask in the app's dialog, with a red button and focus on Keep it, instead
  of a confirmation in the page with a blue Delete. The rename form beside a ✎ is a popover: Escape or a click outside
  closes it, focus back on its ✎, as a menu's does.
- **The drawer over a question, a menu and the page** (#364): a phone turned while a question was open over the drawer
  put the drawer, now a modal sheet, on top of it, hiding the question while it waited; the drawer now changes once
  the question is answered. Escape in a menu opened over the drawer closes only the menu. While a dialog or the drawer
  covers the page, the page behind no longer scrolls under the mouse wheel, so what focus goes back to is still on
  screen. The sheet's grab handle shows in forced colours.
- **Escape in the rename form leaves the drawer open** (#366): at 800 px and wider, where the drawer sits beside the
  page, Escape in the form from a ✎ in it (a result's lab, the Source line's import) closed the drawer too, and focus
  was lost. It closes only the form now, focus back on its ✎, as on a phone.
- **Toasts in a short drawer, and a question asked from a toast** (#369): on a phone on its side (568×320), three
  toasts with an Undo filled the drawer, its body 44 px high, the third toast off the screen, and Alt+N scrolled the
  sheet's handle and title away. In the drawer the toasts now take at most a third of its height, and no more than
  leaves its body half of it, scrolling within themselves with the newest in view; the drawer itself no longer
  scrolls. A question (Undo this import?) no longer takes the toasts in under its buttons: they stay where they were,
  behind it, so Tab from its buttons doesn't reach them.
- **A dialog no longer shifts the page sideways** (#370): with scrollbars that take room (Windows, Linux, a Mac set to
  show them), opening a question or the drawer as a sheet hid the page's scrollbar, so everything behind moved 15 px
  and back. The room it took is kept while the dialog is open.
- **Menus in browsers without anchor positioning** (#356): where the browser can't place a menu itself (Firefox and
  Safari before their releases with CSS anchor positioning), a menu near the foot of the screen opened off it, stayed
  where it opened as the page scrolled, and was drawn at the screen's top left for a moment. It now opens over its
  button where there's no room under it, no taller than the room there is (scrolling inside if it must), placed
  before it's drawn, and it and a tooltip follow their button as the page scrolls or the window changes size.
- **The period menu on a phone on its side, and tooltips at the screen's edge** (#357): at 640×360 or 800×450 the
  Timeline's More… menu fitted neither under nor over its button and ran off the right of the screen; a menu is now
  never taller than the larger room beside its button and scrolls inside, so it always opens on the screen.
  Tooltips shifted to fit the screen touched its edge; they keep 8 px from it, as the comment always said.
- **Tooltip text for the keyboard, touch and screen readers** (#358): tips on things that can't take focus (a lab's
  name in the records, its latest date, a nickname's real name, a range) reached only a mouse. A renamed lab's chart
  now says its name in the records beside the unit; the Labs list's checkbox shows its row's tips on focus and is
  described by them; a key lab's tile says a nickname's real name and "against a range from settings" in its name,
  and shows them on focus; the heatmap's table says a row's name in the records and range in its heading and as its
  ✎'s and ?'s description. Titles that said what's on no screen (the Body and activity tab, the milestone preset,
  Clear dates, Connect, Undo link, Same result, Not the same, Hide, a payment's memo) are tips, and a description
  the name already says (the ✎'s "Rename this lab", a test page link's title) is left out.
- **The last titles on no screen** (#371): nine titles still said what no screen shows (a title shows for neither
  the keyboard nor touch, and screen readers don't reliably read it): the brand link's "Back to your records",
  Overview's medication buttons, Save view… and Make default, the drawer's source links, Add a journal note, a journal
  photo's link and Install app. They're tips now, and the edit history's Undo all N says what it undoes in its name
  ("this edit and the N−1 made with it") and its tip. A browser check walks every page, records tab and drawer for a
  title on a control that says what's in neither its text nor its name.
- **A tooltip on something half out of a strip** (#372): at 375 px the milestone preset, half past the right of the
  period's presets, had its tip run off the screen ("Since Ap…"): a tip over an element half out of the screen wasn't
  brought back inside. Tips are placed from the screen's width now, 8 px inside it whatever their element, and an
  element given focus by the keyboard is scrolled wholly into view in its strip first.
- **The static files' budget is 400 KB** (`tests/test_performance.py`, `docs/performance.md`): Redesign 3's icon sprite
  (10.5 KB, 57 icons) and its components took the stylesheets from 140 to 156 KB, 393.6 KB in all, past the 390 KB
  left for them in #328; 6.4 KB of room is left, and more has to be argued for.
- **An Undo that stays puts back only what's still as its change left it** (#367): since #362 an Undo can come long
  after its change. A target's Clear and a height's Remove wrote the old one back over one entered since; they leave
  the new one now, and say so. On Sharing and Settings, which don't reload when you switch profile, an Undo from the
  first profile did nothing (Sharing) or showed its value as saved in the other profile's section (Settings); it now
  changes its own profile only, the page shown keeping its own values, and a toast says what was undone where. A
  symptom group's Undo goes back next to its old neighbours, so two undone in reverse keep their order, and one made
  since under its name is left as it is, said so, as a Labs view's is.
- **Focus after Save and delete** (#368): Settings' Save drew its section again and focus fell to the page, so its
  Undo had nowhere to give it back to; it's on the section's heading now, and back there after the Undo. Alt+N works
  from a list box, such as the view picker where deleting a Labs view leaves focus (it said "Alt+N goes to it" but
  did nothing). After a click on the drawer's text, which focuses the drawer itself, a toast gives focus back to the
  drawer's first control, not the drawer.
- **The ✎ and ? on their name's line on a phone or touch screen** (#373): since #353 the ✎ was 44 px on a phone or touch
  screen, inside the line, so in the drawer's results it sat 10 px below its name, rows grew (45 to 53 px at 375, 33 to
  53 at 1400 with a touch screen) and at 320 px Hemoglobin's ? dropped to a line of its own; on a Labs chart the ✎ sat
  13 px below the lab's name. The ✎ is 24 px again, in its line, and its 44 px target is drawn around the line instead;
  the name's button and the ? beside it keep all of theirs. In the drawer the ✎ and ? follow the name's last word,
  taking it down with them when they don't fit, never on a line of their own.
- **Two more controls on the components, and a key lab's change line kept together** (#374): Settings → Display's
  "Use this device's" (shown when the browser is in another time zone than the one saved) was the small 24 px button
  beside the 32 px zone field; it's the default size, the field's height. Sources → Type records in's ✕ beside a typed
  result and on a typed record's form were their own 28 × 30 px buttons, 30 px tall beside 44 px fields on a phone;
  they're the quiet button, the fields' height and 44 px on a phone. An Overview key lab's change line no longer puts
  the change alone on its first line ("▼ −0.03" over "since Aug 18, 2026"): the change keeps its "since" with it.
- **Settings' Save keeps the page where it is** (#376): since #368, Save moved focus to its section's heading and the
  page scrolled up to it, by mouse too, so what was just saved went off screen (Overview's home readings at 1400 px:
  from 855 px down to the top). Focus still goes to the heading, for the Undo to give it back to, but the page stays
  put. Settings → Display's "Use this device's", which hides itself once pressed, leaves focus on the zone's field,
  and Labs' "Make default" / "Default ✓", drawn again when pressed, on itself; both dropped it to the page.
- **Undoing a setting of your own after switching profile** (#377): Appearance, Dates and Units are yours, the same on
  every profile, but since #367 their Undo pressed on another profile put the server back and left the page as it was:
  the Theme still ticked Dark, the page still dark until a reload, and a toast naming the first profile. It's drawn
  and said on the page shown now, the theme with it, naming no profile. On Sharing → About this person, a change whose
  request was still on its way when you switched profile (a target's Clear, a height's Remove, a Save) was done with
  no word and no Undo; a toast naming its profile says it now, with the Undo, which puts it back on that profile.
- **Type records in: lab results only when it's being typed in** (#381): its section was always on the page, an
  empty row under whatever other record was being typed in. It's one kind among the others now: the page starts with
  its empty row, adding another kind before anything is typed into it puts it away, choosing Lab results brings it
  back, and removing its last row puts it away.
- **Offline, a link that isn't followed says why, and only why** (#378): since #371 the panel's source links, a journal
  photo's link and the "What is this test?" links kept their tip offline ("Open this import in the import history",
  "Open it full size") beside a title saying they need the server: two tooltips that disagreed, on a link that did
  nothing. Their tip and description are the reason now, with no title, and a test page link's name no longer says it
  opens a new tab while it can't.
- **The heatmap's table no longer scrolls on a phone or touch screen, and the weight tile no longer starts a line
  with "·"** (#379): #373's 44 px target around the ✎ reached 4 px past the table's last row, so the table, whose rows
  fit, scrolled by 4 px (with a 15 px scrollbar where scrollbars take room). On a table's last row the target stops
  at the ✎'s foot. The Overview's weight tile read "▼ −4.3 lb since" / "diagnosis" / "· Nov 12, 2026" at 1280 px and
  on a phone; the "·" is kept with the word before it, "diagnosis ·" over the date. So it is in Body and activity's
  Sleep ("70 min deep" over "· 90 min REM") and Blood pressure tiles and Costs' Payments and "Reduced or forgiven".
- **The browser check's fonts check no longer fails now and then** (#380, `tests/browser_check.py`): it read which
  fonts were fetched as soon as the records loaded, before the Overview's tiles had asked for Source Serif on a slow
  runner. It waits for the tiles and for Source Serif (up to 10 s) now: 20 runs in a row pass with the CPU slowed four
  times (the old read failed 16 of them), and it still fails when Source Serif is never asked for.
- **Type records in: what #381 left** (#384): Costs' "Type in a payment" showed the payment's form above an empty lab
  row again, the picker on Lab results; it shows only the payment's form now, the picker on it. A lab row whose date or
  lab had been changed counted as nothing typed and went, without a word, when another kind was added; any change
  keeps it now. After a save the picker reads Lab results again, as on load. And the saved line ("Saved 1 record. See
  them on the timeline") no longer clears itself a moment after Save, and focus goes to it rather than to the page.
- **The Overview's home tiles no longer start a line with "·", and offline menu items say why from the keyboard**
  (#385): with home readings shown as tiles, Blood pressure and Body temperature read "Nov 14, 2026, 8:05 AM" over
  "· at home · Typed in", and Blood glucose had a line of its own starting with "·"; each "·" is kept with the word
  before it, as #379 did for the other tiles, and a time with its AM or PM. Offline, your menu's Sharing, Sources,
  Settings, Account and Getting started, still reached with the arrow keys, gave the reason they do nothing only as a
  title, which the keyboard never shows; it's their tooltip and description now.
- **Type records in after Save: the saved line in sight, a failure's reason kept, and links to where things are**
  (#387): on a phone the line focus goes to after Save was under the new toast; it's scrolled clear of it now. A save
  that failed said why for a moment, then "1 result ready to save." took its place; the reason stays until something's
  changed. And a payment's saved line and toast said "See them on the timeline": payments and claims link to Costs
  now, problems and upcoming appointments to the Overview, the rest to the timeline as before.
- **Type records in keeps what's typed** (#388): on a Sources page whose address names the profile (as Costs' and the
  Overview's links give), Add → Type records in loaded the page again and lost everything typed, without a word. On
  Sources, Add's ways in only change the section now, and leaving the page with something typed in and not saved asks
  first, as Settings does. Arriving from Costs' "Type in a payment" puts focus in "Paid to" rather than on the page.
- **A key lab's "as of" on a line of its own, and a toast's ✕ beside its words** (#389): once a lab dated today was
  typed in, the key lab tiles' "· as of Oct 17, 2026" could start a line with its "·". The "as of" is on a line of its
  own now, under the change, as the fonts drew it anyway, with no "·" to strand, and the tiles keep their height when
  the fonts arrive. A toast with two actions could wrap its ✕ onto a line of its own; its ✕ stays on the first line,
  at the right, with the actions under the words.
- **Log out asks about what isn't saved first** (#391): Log out signed out, then the page's own "Leave site?" asked
  about the lab typed in, the Settings section changed or the upload on its way, too late: Stay left a page that
  couldn't save. Every page's Log out now asks first, in the app's own dialog, and signs out only once you say so.
  And on Sources, Add's items (which only change the section since #388) show it as the sidebar does: from the top
  of the page, with its name said.
- **The static files' budget counts what's sent** (`tests/test_performance.py`, `docs/performance.md`): the stylesheets,
  fonts and icons as nginx sends them, stylesheets and icons compressed, not as they are on disk, where comments
  counted as much as rules. 281.9 KB is sent today (396.3 KB on disk), and the budget is 310 KB, room for Redesigns 4
  to 7. nginx now compresses the SVG icon sprite too (10.5 KB on disk, 3.2 KB sent).
- **Changes update the page in place** (#271): logging a dose, setting a reminder, saving or deleting a journal entry,
  correcting a record (and linking two results as the same) loaded the whole page again, losing where it was
  scrolled and what the panel showed. The records page keeps its records, settings and watch data in a small store of
  its own (`www/js/store.js`), and the API's reply to each of these changes carries what changed (an edit's carries
  the records, since it can change any of them): only the views that show that part are drawn again, the panel
  shows what it showed, and focus stays where it was. Body and activity's "Shade hospital stays" and Costs' "Denied
  only" and type of care keep focus too when they redraw their tab. Switching profile still loads the page again.
- **The same top bar on every page** (#264): Sources, Sharing, Settings, Account, Admin and Getting started showed
  the brand and the page's name, and the records tabs were only on the records page. Every page now has one bar: the
  brand, a **profile menu** (switch profile, each with your role; About this person, Settings, Sources and Sharing
  for that profile; New profile), the records tabs as links (one from Settings opens that tab), **Add** and **your
  menu** (Account, Display, Admin, Getting started, light or dark, Log out). Add has two groups: Today (Log a dose,
  which opens the Overview's "Today's medication doses"; Journal entry; Home reading, a blood pressure's form under
  Type records in) and Records (Upload, Connect, Type in, Health Link). Tab and Enter go from tab to tab instead of
  the arrow keys, and a tab picked opens as a View Transition, at once when less motion is asked for.
- **Tabs that don't fit go under More** (#265): as many tabs as fit, in the profile's order, the rest under **More**,
  which ends with **Edit tabs…** (Settings → Tabs). The tab shown always stays in the bar, taking the last place.
  All five fit at 1,100 px and wider (all six at 1,400 px since the Medications tab, #275); on a phone they're the
  bar at the screen's foot (#268).
- **The drawer: one layout for every record, docked on wide screens** (#270): every kind of record (and a journal
  entry, a cycle record, a medication's history) opens the same way: its kind's icon in its colour, the title, one
  line of what it is and when, and a ⋯ menu with the corrections (Hide, Rename, Change category, Fix date, Merge…; a
  journal entry's Edit and Delete), which no longer look like part of the record. Under them, its three or four key
  facts in boxes (a visit's provider, place and diagnosis; a claim's status, billed, paid and your share), then the
  record, the actions that go somewhere (Show this day in Labs, Medication history, Add a journal note) and where it
  came from. Nothing is said twice: the line under the title no longer repeats the details ("Pharmacy fill · … ·
  Pharmacy fill"), a visit has one Source line (with what the record itself names, "as recorded: …"), a lab day's
  results don't repeat its time, and a value keeps its unit on its line on a phone ("14.4 g/dL"). At 1200 px and
  wider the drawer is docked beside the page, which moves over and is drawn again for its width instead of being
  covered, and focus goes back to what opened it; narrower it covers the page's side as before, and on a phone it's
  the bottom sheet (#262). While a record's details load it shows their shape, and a row of the Timeline's list grows
  into the drawer (a View Transition, where the browser has them and motion isn't reduced). Another record still
  opens in it without closing it.
- **One sidebar for Sources, Sharing, Settings, Account and Admin** (#266): the four copies of it are one component
  (`sidebar.js`). Every page's sidebar has its search, which shows the parts of any group that mention what's typed
  or says that none does, with a button to clear it; its groups under labels; the group's title as the page's
  heading; a card's own title only beside another card (Share links no longer says "Share links" twice); and the
  "not saved" mark. Sources' groups are Connected (portals and health plans, phone and watch), One-off (upload, type
  in, Health Link) and History; Admin's are People, Data safety, Connections and Lab matching. The five pages are up
  to 1280 px wide, not 1120. Every address is the same, and what moved to another page is sent on by `moved.js`
  alone; the service worker keeps the new script (`sanguity-shell-v6`).
- **About this person and Targets are on Settings** (#267), under This profile, beside the settings they feed (ranges,
  BMI, growth charts, heart rate zones), with the height history (`about.js`), for the same people as before: owners
  and editors change them, viewers see them. Milestones have a group of their own, and visits counted as workouts
  are Workouts.
  The old addresses (`sharing.html#about`, `#targets`) open them there, with the profile, and every link to them
  (Body and activity's heart rate zones and BMI, a height typed in, the ranges' note) goes there.
- **A command palette** (#273): only the Timeline had a search box, and each sidebar's search found things on its
  own page. **Ctrl+K** (⌘K on a Mac), **/** when you're not typing in a field, or the top bar's new **Search** opens
  one box on every page that finds actions (what Add offers you, New share link for a profile's owners, light or
  dark), the records tabs, every page's sidebar groups and the parts worth going to by name ("password" finds
  Account's Password, "units" Display's Units), lab names (charted on Labs) and events (the Timeline's index, opened
  in the drawer, or the Timeline searched for them). Off the records page the profile's labs and events are read
  from the API the first time it opens there. The arrow keys move through what it finds and Enter opens it; a
  screen reader hears it as a combobox and its list. "/" can be turned off at its foot. The pages' groups are one
  list now (`groups.js`), which the sidebars and the palette share; the service worker keeps the new scripts
  (`sanguity-shell-v8`).
- **Phones: the tabs at the foot of the screen, and a top bar of one row** (#268): at 390 px the top bar took three
  rows and, with the period, over a quarter of the screen before anything to read, and the tabs' row scrolled
  sideways, cut to "ody and activity". On a phone the top bar is one row now: the brand, the profile menu, then Add and
  your menu as icons (their names still said). The records tabs are a bar fixed at the foot of the screen, clear of
  the home indicator: each tab an icon over a short name ("Body"), 44 px or more each way, in five places (four and
  More once more than five tabs are shown, the one open always among the four). The page, the toasts, Settings' Save
  bar and the heatmap's month axis end above it, and what takes focus is scrolled clear of it. Under 500 px tall the
  tabs are a row in the top bar again, which scrolls away with the page as before.
- **Phones: the period, the filters and the menus as sheets** (#269): on a phone the period is one pill naming it
  ("Last 2 years ▾") instead of seven presets scrolling sideways and More…; it opens a sheet from the foot of the
  screen with every period (the presets, each milestone, the calendar years) and the date boxes for custom dates. On
  the Timeline, Filters opens a sheet with the search, a checkbox for each kind of record with its count, Reset
  filters and Done, instead of 11 chips on nine rows. The top bar's menus (the profile's, Add, yours, More) are sheets
  there too. Each is the sheet of #262: worked by touch or keyboard, closed with Escape, its ✕ or a swipe down.
- **One save model for Settings, Sharing, Account and Admin** (#272): there were five ways a change was saved. Now a
  simple preference (the theme, units, the time zone and date format, a tick such as a home reading's tile or a
  measure the visit summary ticks, Admin's sync switches, the calendar feed's options, offline records) is saved as
  it's changed, a toast saying so with an **Undo**; the theme shows as it's picked, this browser's own choice giving
  way to it. Lists and values (key labs, names, ranges, milestones, workout rules, tabs, About this person's details
  and every target, the visit summary's questions, Admin's sync numbers) are marked "not saved" and wait for **one bar
  per group** at the foot of the screen, "3 changes · Discard · Save", instead of a Save per section (five on
  Dashboard) or per target (six on About this person); the questions are no longer saved as you type. Its Undo, and
  focus on the section's heading without scrolling, are as Save's were (#359, #367, #368, #376, #377). Reset to
  defaults (now with an Undo, asking first only when it would lose changes not saved) and the "your own" or "set for
  this profile" mark show only when something isn't the default. A profile renamed and another person's editor or
  viewer role changed have an Undo too; what can't be undone or touches security still asks first. Leaving the page,
  logging out or picking another profile with changes not saved still asks, on Sharing and Admin too.
- **Costs: what you paid first, then the claims** (#278): fourteen figures came before any chart, and the out-of-pocket
  part interrupted the claims halfway. A **Claims | What you paid** switch now shows one at a time, each with three
  figures first (your share, paid by insurance and billed; or the total out of pocket, the payments and the claim
  shares with no payment) and the rest under **More figures**, so at 1,400 px the claims' chart is on the first screen
  (on a phone 700 px down, not 3,000). Money is right-aligned in tabular figures, a claim's status shows only when it
  isn't "processed", and under 600 px each claim is a stacked row (its name and your share, then when, who and what,
  then billed and insurance paid), so the claims no longer scroll sideways and hide your share.
- **The command palette opens the best match, finds everyday words, and stays within reach offline** (#403): Enter
  opened the first group's first match and a word was found inside another, so "hem" opened Dark mode ("theme"),
  "alt" Paste a Health Link and "cre" New profile. Now one ranking runs across every group (a title starting with
  what's typed, then each word starting a word of the title, then what else it's known by), always from the start of
  a word, and Enter opens the best: Hemoglobin, ALT, Creatinine. "dob", "date of birth", "child", "doctor" (Share
  links and the Visit summary), "medication" and the current medications' names (Log a dose), and "kg" (Units) find
  their places. Offline, pages and settings and what opens them aren't listed, as the menus don't follow them, and
  it says so. Opened from a menu, Escape puts focus back on the menu's button. A sidebar's search that finds nothing
  offers **Search everywhere for “…”**, the palette with the words; Settings' box is "Find in Settings", as the others are.
- **The command palette on a phone, offline and while the records load** (#412): on a phone, where Add's list is in
  its sheet, the palette found none of Add's actions ("medication" found nothing, "upload" only the Sources page); it
  reads Add's list wherever it is now. Offline on the records page it offered New profile, which opened the guide
  from the browser's copy, and Log a dose, which Add shows disabled; neither is listed now. "child" finds New profile
  again. Off the records page, Enter pressed before the records had arrived opened the best of what was there ("cre"
  opened New profile); it waits for them now and opens the best match then (Creatinine), unless an arrow key picked one.
- **A preference on its way to the server isn't "not saved"** (#407): while a unit, the theme or a tick was being
  saved, the bar showed "1 change · Discard · Save", the setting "not saved" and the sidebar its dot, and leaving
  asked; Discard then showed the old value though the new one was saved. Now one on its way counts nowhere, and the
  bar's Discard of other changes leaves it as picked; only one the server refuses waits in the bar, saying why
  (Settings and Admin's sync defaults).
- **Units changed in Display reach About this person and Targets at once** (#408): heights and targets stayed in the
  old units until a reload. Saving or undoing Units draws them again, keeping what's typed there (a target typed in
  °C becomes °F with the unit).
- **The account pages' leftovers** (#409): Admin → Backups' schedule had a Save of its own; how often is now saved as
  it's picked, with an Undo, and how many to keep waits in the bar, marked "not saved", with the sidebar's dot and the
  question before leaving; turning backups off or keeping fewer than would stay is still asked first. On Sharing,
  changing a role or renaming the profile, and their Undo, leave focus where it was instead of on the page. Sources →
  Phone and watch no longer says its title twice (its upload card is "Upload from the phone"). The sidebar's "not
  saved" dot shows in forced colours. A group of one card (Milestones, Workouts) has its Reset to defaults beside the
  group's title, and Workouts' card is named Workouts.
- **One theme** (#410): your menu's Dark mode or Light mode changed only this browser, while Settings → Display kept
  the account's theme and still showed "System". Now it saves the account's theme, as Display does, with an Undo, and
  Display shows it; the command palette offers one theme entry. (Someone who must change their password first, and
  can't save settings yet, still picks one for that browser.)
- **The drawer keeps focus and its place when the page behind it is drawn again** (#404): closing it after a
  correction saved, a dose logged or removed, a journal entry saved or a resize put focus on the page itself, since
  the row or button that opened it had been drawn again. What opened it is found again after every redraw (a
  Timeline or Overview row by its record, so a rename doesn't lose it), and Escape or ✕ takes focus back there. A
  dose logged beside a medication's drawer, or a correction or "Same result" deep in a lab day, drew the drawer again
  at its top with its log folded; it's drawn again in place now, its scroll, what's open and "Show all" as they were.
- **The offline copy follows the changes made on the page** (#405): with Offline records on, a dose, a journal entry, a
  reminder or a correction made since the page loaded wasn't in the copy (reloaded offline, it showed the records as
  they were loaded), and since the server's records had moved on, nothing opened after the change was kept for
  offline until the next full load. Each change's reply now says the records' revision after it (`X-Records-Rev`),
  and the copy takes the change from the same reply the page puts in place, so it stays as the page is and keeps
  collecting what's opened. Costs' out-of-pocket mark loaded all the records again for its part and drew Costs itself,
  emptying the copy's details; its reply carries the out-of-pocket part now, put in place through the store.
- **The drawer says each fact once, by meaning too** (#406): a hospital stay said "Hospital stay" twice in its head
  and its hospital again under it; a medication listing's "Listed since", a fill's "Filled", a vaccine's "Given" and
  a result's "Collected" repeated the head's day in another format; a medication's history had its own list, with
  "Started" and "Still listed" saying what its head said; and an edited record said "Edited" twice. The head says the
  kind once (a stay's title is its hospital, the line under it "Hospital stay" and its dates), a fact that's a day the
  head names or that starts with the place its title is says only what's left ("Where: Oncology unit", "Admitted:
  9:40 PM"), a medication's history has key facts in boxes like every record, and "Edited" is said with the edits.
- **The offline copy follows a source's new name, and the settings saved on the records page** (#416): renaming a
  source from the drawer's Source line left the copy with the old name and the old revision of the records, so
  nothing opened after it was kept for offline (a lab day opened then said offline that its details weren't kept).
  Its reply now says the records' revision after it, and the copy takes the new name. A lab or a source tag renamed,
  a Trends view saved and the journal's groups changed on the records page reach the copy's settings too, where
  offline showed them as they were when the page loaded.
- **The drawer shows what was opened, and focus comes back to something in sight** (#417): with a medication listing
  or fill opened from its history, a dose logged from the Overview turned the drawer back into the medication's
  history, since a listing has the medication's name; the history is drawn again now only when it's what the drawer
  shows. Closing the drawer lost focus to the page after a record opened from the command palette by Ctrl+K, after
  a phone's Add → Journal entry, and after Hide took its Timeline row away. Now focus goes back to what had
  it before the palette opened (found again once the Timeline is drawn), to Add (not the item in its closed sheet),
  or, with that gone, to the record's row, the row now where it was, or the list's heading. Deleting a profile in
  Settings puts focus on the page's heading.
- **Closing the drawer leaves the page where it was** (#421): a record opened by a click on a Timeline chart's mark
  (which can't take focus), then closed, scrolled the page from the top to that record's row far down the list
  (13,902 px at 1100 px wide), and at 1400 px left focus on a row out of sight, since the page was laid out again
  as the drawer undocked. Focus now goes back once the drawer has closed and undocked, without scrolling: to what
  opened it, or else only to something in sight (the record's row, the row now where it was, a heading such as the
  chart's, or a control in the view).
- **The drawer says a count, a supply and a start time once** (#418): a conversation said "2 messages" above its fact
  "Messages 2", an imported pharmacy fill "30-day supply" above "Days' supply 30", and an irregular rhythm
  notification "Period it covers: Nov 3, 2026, 2:00 AM – Nov 3, 2026, 4:10 AM" under a head that says when it began.
  What the line under a record's title says that a key fact says in other words is left out, and the period says
  only its end ("to 4:10 AM", with its day when it's another).
- **The top bar's links open the profile shown** (#397): with a browser tab for each child, Add's links (Log a dose,
  Upload files…), Display and Getting started opened whichever profile had been picked last in any tab, not the one
  shown. Every link in the top bar to another page now carries the profile shown (`?profile=`), as the tabs, the
  profile menu's pages and the command palette's links did.
- **A long profile name stays in its place** (#396): on a phone a name of more than about 13 characters ran over
  Search and Add (a tap on Search opened the profile menu), and on a wide screen it was cut at 16 characters with room
  to spare, shown whole only inside its menu. It's cut short inside its own place now, its ▾ kept, taking the room the
  bar has; where it's cut its whole name is its tip, and still its button's name.
- **More is always whole** (#395): between 701 and 1,330 px wide the tabs' row could shrink and scroll, cutting More
  through or hiding it (on an iPad held upright, or a wide screen with the drawer docked), so the tabs under it
  couldn't be reached. The tabs never shrink now: the profile's name is cut short first, and where not even one tab
  fits beside More, it goes under More too and More takes its name ("Labs ▾"). The tabs are a little narrower, so all
  five still fit at 1,100 px. With the drawer docked, the page is laid out for the room it has: up to 1,500 px wide,
  Labs' list and charts, the Overview's columns and the Timeline's rows are as on a screen 900 px wide.
- **The top bar's small things** (#400): Search is the size of Add and your menu beside it (44 px on a phone or a
  touch screen, where it was 32 or 24 px wide); your menu's name starts with what it shows ("demo, your menu", so
  speech input can say it); and a link from a menu to a part of the page you're on (About this person, on Settings)
  puts focus on its heading, as the command palette's links do, instead of leaving it nowhere.
- **Edit tabs… always in reach** (#398): it was only under More, which isn't there when every tab fits (on a wide
  screen, and on phones). It's in the profile menu too now; it lands with focus on Settings → Tabs' heading (one
  heading: a section of one setting with the same name, as Tabs, Units and Milestones are, no longer says it twice),
  the command palette finds it by "edit tabs", and a new order or a tab hidden there shows in the top bar once it's
  saved, not after a reload. Its help no longer mentions the arrow keys, which #264 replaced.
- **The top bar follows the profile you switch to** (#415): switching profile on Sources, Sharing or Account kept the
  last profile's tabs (a tab it hid stayed out of reach); the new profile's are shown now, on every page. Someone who
  can only view a profile is no longer offered Edit tabs…, which led to switches they couldn't turn. A page opened
  without a profile in its address (after signing in, `/`) now says the one it shows (`?profile=1`), so reloading it
  after another browser tab switched profile keeps it. In forced colours the tab shown, and More when it names the
  tab shown ("Labs ▾"), are marked in the system's highlight; neither was.
- **One icon per thing** (#399): the same item had different icons in different places (Display a gear in your
  menu and a sun in Settings; Body and activity a heart on a phone and a pulse in the palette), and one icon stood for
  several things (the pulse was a home reading, Workouts and Body and activity). Each place now has one icon wherever
  it's shown (the top bar and its menus, a phone's tab bar, the sidebars, the command palette), from one list
  (`groups.js`, `sgIcon()`), and no icon is two places': Display is a screen, Account a key, Workouts a dumbbell, a
  home reading a gauge, New profile a person with a plus, and the groups that shared an icon have their own (16 icons
  added to the sprite).
- **Add follows your role on the profile shown** (#401): Add (and the command palette's actions, which copy it)
  offered every way to add to someone who could only view the profile, on every page but the records page, and there
  to anyone who could add to some other profile; Upload files then said twice that they could only view, and Log a
  dose that there was no current medication when there were. Now its items are for the owners and editors of the
  profile shown, on every page and as you switch profile, and none at all leaves Add out. Log a dose is offered on
  the records page only with a current medication, and from another page says why when there's none to log or the
  profile is one you view. On a profile with no records yet, Log a dose and Journal entry from another page did
  nothing; the first says why and the second opens its form, the entry kept for when the records arrive. Sources
  lists only its Overview and Import history to someone who can only view the profile (as Sharing leaves out its
  owners' groups), and an address naming another, the old import page's, opens the Overview.
- **A profile's name and deleting it are in Settings, and there's one New profile** (#402): renaming and deleting a
  profile were still under Sharing → Profiles after About this person moved to Settings (#267), its card titled "This
  profile", and someone who could only view a profile got a Profile group holding only New profile, a second way to
  make one beside the profile menu's. Now **Settings → This profile → Rename or delete** has them, for the profile's
  owners only, with every question deleting asked before: it's behind "Delete profile…", offers Export everything
  first, and goes ahead only once the profile's name is typed exactly, which the server checks again. New profile is
  the profile menu's alone (the command palette's opens it). Sharing's groups lose their "Sharing" label, which only
  repeated the page's title. The visit summary's **Measures ticked at first** moved from Settings → Dashboard to
  Sharing → Visit summary, beside the summary they tick (owners and editors set them, each tick saved as it's made with
  an Undo; Start from a condition still fills them in), and **Names** (lab nicknames) from Dashboard to Labs and
  ranges. The old addresses (`sharing.html#profile`, `#newProfile`, `settings.html#sec-summary`) land in the new
  places; the service worker keeps the new script (`sanguity-shell-v9`).
- **The account pages' last loose ends** (#419): undoing a tick under Sharing → Visit summary → Measures ticked at
  first left focus on the page, since the boxes were drawn again; it goes back to the tick now. Units is one setting
  for its four kinds, so a second unit picked (lb, then ft/in) waits for the first's answer, and leaving the page
  before it came lost it; it's sent as the page is left now (each such save goes with `keepalive`). Someone who isn't
  the profile's owner following `settings.html#profile` (or Sharing's old address for it) landed on Dashboard with
  nothing said; they're told only a profile's owners can rename or delete it. Rename or delete's name field shows its
  label, "Profile name". docs/database.md no longer says About this person is changed on Sharing.
- **The other pages offline** (#413): offline, only the records page knew it. Settings, Sharing, Sources, Account,
  Admin and Getting started opened from the service worker were an empty shell (Settings showed only its search
  box, Account its forms), with no banner, and their command palette opened every page and setting ("password" went
  to Account's password section, empty). Opened offline, each says so in the records page's banner ("Settings needs
  the server…"), with a link to the records kept on this device (or that it keeps none), and shows nothing that needs
  the server: not the page's own part, not the menus' links to other pages (they say why, as on the records page),
  not the palette's pages and settings. It opens itself once the connection is back. A request that can't reach the
  server says "You're offline. This needs the server." instead of "Failed to fetch", and a page that goes offline
  while it's open says changes need the server until it's back. The service worker keeps the new script
  (`sanguity-shell-v10`).
- **Dark and Light mode switch offline again** (#414): since #410 your menu's (and the palette's) Dark mode saved the
  account's theme, so offline it went back, saying it wasn't saved (or "Failed to fetch"). Offline it changes for this
  browser for now, says so, and is saved for the account once the server answers again.
- **The command palette waits only when it has to, and offers only what you can use** (#423): on the records page, the
  first after signing in, Enter pressed before its records were drawn opened the best of what was there ("cre" opened
  New profile) and "hem" said "Nothing matches" even once they had arrived; it waits for them there too, and the list
  is drawn again when they're in. Elsewhere Enter no longer waits when nothing still to come can beat the match
  ("account" opens Account at once), and one picked with the arrows stays picked as the records arrive. Someone who
  can only view the profile isn't offered Settings → Dashboard → Tabs, and the records page offline with no copy kept
  lists nothing that needs the server.
- **Units picked before another profile, the why's look, and an empty profile's tabs** (#425): lb then ft/in, then
  another profile picked at once, lost ft/in (the second save, waiting for the first's answer, was dropped with the
  switch); both are saved now, and the other profile is shown once they are. Units are yours, the same on every
  profile; a tick that's the profile's own is saved to the profile it was made on, its toast naming it. The note saying
  why a group isn't yours to use was green, as a save is; it's in the style of the line above it now. The records
  page applies an empty profile's own tab layout, as the other pages do.
- **Log out offline signs you out** (#422): offline, Log out went to the sign-in page as if it had worked, but the
  sign-in on the server was never ended, so opening the app back online was still signed in. Now the device's copy is
  deleted at once and the sign-in page says the sign-in on the server ends once this device reaches it again; until
  then the app opens on that page, which ends it as soon as the server answers (signing in waits for that) and says so.
- **Offline: the theme you picked, the connection coming back, and a heading** (#424): Dark or Light picked online
  (your menu, or Settings → Display) didn't reach the offline copy, so offline the records page went back to the
  theme the records were loaded with, and every page opened offline after it. The copy takes your own settings as
  they're saved now. The records page offline stayed "Offline · read-only" after the connection came back, with a
  theme picked offline unsaved, until a reload; it goes back to live data by itself now, as the other pages do, and
  saves the theme. A page opened offline had no visible heading; the banner carries the page's own ("Settings",
  "Records" when this device keeps none).
- **Body and activity's cards stay put on a phone as the fonts arrive** (#426): a chart card's heading beside its
  Chart | Table fit in the stand-in fonts and in the real ones, but not in Source Serif beside Inter's stand-in, so for
  a moment the control dropped under it and the cards below jumped (the browser check's font swap failed now and
  then). A heading beside a single control now wraps in its own column instead, which the control's height on a phone
  holds two lines of, so the swap moves nothing; at 320 px the longer headings sit beside the control too. The
  browser check lets Source Serif through first, so it catches that every time, and checks Body and activity at
  320 px too.
- **Offline: Settings → Display's theme, dates and units, and pages coming back by themselves** (#428): with a profile
  picked, Settings saves your theme, date format and units through the profile, and the offline copy didn't follow
  those saves, so the records page offline showed the theme, dates and units the records were loaded with (and dates
  offline were always in the browser's format). The copy takes them now, and the records page offline shows dates in
  your format. A page opened offline (Settings, Sources…) went live again only when the browser said it was online;
  it asks the server every few seconds too, as the records page does, so it opens once the server answers.
- **Log out offline: nothing left for the next person, and no other tab keeping you signed in** (#429): a theme
  picked offline waited on the device after Log out, and was saved for the next account signed in there; it goes at
  sign-out now, with anything else the sign-in left waiting. Another tab left open stayed signed in, and kept the
  sign-in on the server alive once back online; every open tab goes to the sign-in page as soon as you log out in
  one, and the sign-in on the server ends from there once it's reached.
- **An empty profile's theme, the palette's waiting Enter, and the banner by an open form** (#430): a profile with no
  records ignored the account's theme (Dark showed light); it's applied as with records. In the command palette, Enter
  pressed while the records were on their way, then an arrow key, opened the arrowed choice by itself once they came;
  the arrow takes the waiting Enter back, and the choice opens on its own Enter. On the records page, back online with
  a form open, the banner still said "Offline · read-only" while Save already worked; it says you're back online and
  that the latest records load once it's closed.
- **An account with no profile gets its own theme on the records page** (#433): the records page didn't apply the
  theme of an account with no profile, and sign-out left the last account's theme in the browser, so after someone
  with Dark logged out, the next account showed dark there whatever its own was. It's applied now, and sign-out
  leaves no account's theme behind.
- **Log out asks about every open tab's unsaved changes** (#432): Log out asked only about the page it was chosen on,
  so changes not saved in another tab (a name on Settings, a lab typed in on Sources) were lost without a word as that
  tab went to the sign-in page. It asks every open tab now, online or offline, and names those with changes not saved
  ("Changes not saved in Settings and Sources (other tabs) will be lost"); Stay keeps everything, and Log out sends
  every tab to the sign-in page, online too.
- **The Timeline's kind chips stay put as the fonts arrive** (#434): at 1280 and 1400 px the chips took a row more in
  Inter than in the stand-in font drawn before it, so everything below jumped 40 px once it arrived. Each chip's words
  now take the room they need in the stand-in, a little more, whichever font is drawn, so no chip moves; the browser
  check's font swap covers the Timeline at 1280, 1400 and 375 px.
- **Log out waits for a busy tab, and the first page after signing in has the account's theme** (#436): Log out asked
  the other open tabs for 150 ms, so one busy for longer (drawing, or a phone's in the background) wasn't named and its
  changes went without a word; it waits 600 ms now. And since signing out forgets the account's theme (#433), the first
  page after signing in started in the system's until the settings came; signing in now asks for the theme first.
- **Body and activity in four sections** (#276): its cards were in the order they shipped, so heart rate zones sat
  between steps and heart rate, and blood pressure three cards from heart rate; its tiles were in another order. Now
  it's **Body** (weight, body composition, BMI, growth), **Vitals** (heart rate and HRV, blood pressure, glucose,
  temperature, oxygen, breathing rate), **Sleep**, and **Activity and fitness** (steps and workouts, heart rate zones,
  VO2 max), each under its heading with its own tiles, which jump to its cards, and a bar of the sections above that
  jumps to each. A section with nothing in it is left out. Shading hospital stays is under "Show on charts", as on
  Labs, and the phone's last sync sits apart on the right.
- **The Overview grouped by question: today, labs, readings, the record** (#274): it opened on 12 lab tiles, 11 saying
  "In range", and Upcoming started 1,217 px down at 1400 px (2,694 px on a phone). It's in groups now, in the same order
  at every width: **Today** (today's doses, Upcoming with "in 8 days" and **Prepare a visit summary**, when the watch
  last synced), **Key labs**, **Readings** (the watch's, the scale's and the home readings in one row), the **Health
  record** (problems, allergies, immunizations) and **Recent**. Today's doses and the next appointment are on the first
  screen at 1400 and 390 px. The key lab tiles keep the person's order, grouped by panel, show a status only when it's
  high or low, and the header says once what the changes are since; it also lists what's outside its range at its
  latest result, a key lab not tested again since included, where Magnesium could say ▲ High above "Outside reference
  range at latest draw (0)". An upcoming appointment opens its details in the drawer. Recent lists clinical records
  only, with the watch's workouts summed in one line.
- **The Timeline: events by day, workouts folded, its filters beside the list, the journal a view of it** (#277): 97
  of the last year's 119 events were watch workouts, each row was 63 px tall with its kind about 1,100 px from its
  title and its date wrapping on a phone, and the list stopped at 600 rows, which ten years of records reach. Now the
  Events list groups a day's events under its date, said once (its number over its weekday) under the month's
  heading, with each event's kind small beside its title. Workouts stay on their lane and are left out of the list
  unless **List workouts** is on (or Watch is the only kind shown); listed, a day's several fold into one row ("3
  workouts · 2 h 10 m") that opens to each. The list draws 400 events at a time with **Show more**, and the browser
  skips the months off screen, so ten years list everything within the performance budgets. The seven count cards,
  which repeated the kinds' counts, are one line over the list: the lab draws, results and those out of range, and the
  workouts. The kinds and the search moved from the records bar, where they sat on every tab, into the Events card's
  header (on a phone, its Filters button opens the same sheet); the records bar holds only the period. And the
  journal, a card between the chart and its list, is a view of the tab: **Timeline | Journal**, as Labs has Chart |
  Heatmap, at `#timeline-journal`.
- **Labs grouped by panel everywhere, and one header above the charts** (#279): the Labs list put a lab under its
  panel only once it had 40 results, so the metabolic panel was "Less frequent" in the list and a panel of its own in
  the heatmap, and the Overview's tiles and Settings' key-lab list weren't grouped at all. One grouping now serves the
  list, the heatmap and its table, the Overview's key labs and Settings' key-lab list and its preview: each lab under
  the panel its results came in, the most measured first on Labs and in the order chosen elsewhere (a key lab moves
  within its panel), and the labs with no panel, or alone in theirs, in Other, last, collapsed in the list until
  opened. Above the charts, the view switch, Show on charts, a Legend and an ⓘ (the drag hint and how to zoom) share
  one row, with the not-medical-advice caption under it.
- **An import review screen: new, already here, or possibly the same** (#282): an import waiting to be saved said
  "Ready to import." over a bulleted list of counts, each unknown lab name had a list of about 60 series to scroll,
  and its button said only Save. The review now names the format and the dates ("C-CDA health summary (XML) · Jan 15,
  2025 – Jun 10, 2026"); has a tile per kind of record, its icon in the kind's Timeline colour, with a few of what's
  new in it (the server sends them with the preview, "samples"); a bar of how many records are new, already here and
  possibly the same as another source's; and the lab names to match as a table, each series typed with a list to pick
  from (a name that isn't a series is refused, saying so at its box). Its button, in a bar at the foot that stays in
  view, says what it does ("Add 6 lab results"), following the duplicates ticked; an upload that's all duplicates
  has nothing to add until one is. Duplicates and possible matches still act only when ticked, and nothing is saved
  before the button.
- **A Medications tab** (#275): medications showed in six places, but only a medication's drawer held one, so
  nothing answered "what is she taking now?". A tab after Body and activity has **Today** (each of today's doses,
  logged with Taken, Taken late or Skipped: the dose log lives here, and Add → Log a dose opens it), **Current** (since
  when, as listed, the last fill, with a link to its claims on Costs, and the reminders' times; a row opens its
  drawer), **Past** (closed until opened) and the medications over the records bar's period. It's hideable like any
  tab; a tab layout saved before it gets it after Body and activity, not at the end, on the server and in a copy kept
  offline. With six tabs, a phone's bar shows four and More, and from 1,100 px down some go under More.
- **The Medications tab: its Costs link, Past, today's doses in the lane, and offline** (#439): "Its claims on Costs"
  opened What you paid, empty, when Costs was last left there; it opens Claims now, with the drug's claims listed and
  focus in their search. Past closed again whenever the tab was drawn again (a dose logged, the window resized); it
  stays as it was left. A dose logged today fell outside the lane at 30 days, 1 year and 2 years, which end at the
  records' last day; the lane runs on to it. Its heading said "Over since diagnosis (Apr 14, 2025)"; it says the
  period: "Since diagnosis (Apr 14, 2025)", "The last 30 days". Offline, Taken, Taken late and Skipped each failed
  with "You're offline"; on the tab and the Overview they're disabled now, each saying why, as Add's Log a dose is.
- **The Overview's Today: a line per dose, a way to Medications for everyone, and groups that say what they'd hold**
  (#440): with reminders at 8:00 and 20:00 on three medications, six doses of about 85 px each pushed Upcoming under a
  phone's tab bar. Each dose takes one line now, with Taken as its one button and Taken late and Skipped under its ⋯,
  and the Overview shows the next three by time, from the latest reminder time that has come, then "3 more on
  Medications". The way to the Medications tab is there whoever is looking (a viewer with nothing logged today had
  none), drawn as Open Costs is, a button with its arrow, and a Ctrl-, ⌘- or Shift-click on it opens a new tab. A
  medication with no reminder time says "Any time" on the Overview as on the tab, not "Today" under Today. On a profile
  with little in it, Today, Readings and the Health record say what would be there, as Key labs did, rather than
  vanishing.
- **Help text: one line under a heading, the rest behind ⓘ** (#280): most cards ran heading, hint, "More about this",
  then content, with up to six lines of hint before the first control (Account's offline records) and 26 "More about
  this" toggles across the pages. Now a heading has at most one line of hint at 1,400 px. A card's background (how it
  works, what stays private, where its numbers come from) is behind an ⓘ beside its heading, named "About" and the
  heading, which opens the words under it as Labs' Legend does (a sheet on a phone) and closes with Escape, focus back
  on it; a card alone in its group has it beside the page's title. Steps read while doing something are in a
  disclosure named for them ("How to set up Health Auto Export on an iPhone"). What someone needs in order to act stays
  in full, at 14 px: what to upload, what a field expects, a warning before turning something on. Settings' own help
  splits the same way (a line break in the server's words), and no disclosure is labelled "More about this".
- **Sources' Overview is a hub, with what's waiting for you** (#283): no page read the server's import jobs, so an
  import whose preview was left open (the tab closed before Save or Cancel) waited with no way back to it. Now
  **Waiting for you** heads the Overview: each import left at its preview, a portal's first pull among them, with
  **Review** (its preview, opened there) and **Cancel import…**, and each portal whose access ended or that stopped
  syncing, with the way to it. Add lists it too, first under Records, with how many, while something is waiting. Below
  it, one card per way records come in, each with how it's doing ("Connected · synced 2 h ago", "Not set up") and its
  last activity, opening its section; a profile nothing has come into yet has an empty state with a picture. On a phone
  these cards are the way into each section, in place of a sidebar that showed two and a half of its seven, with the
  way back above every other section. An import's card once it's saved, failed or cancelled goes when another section
  is shown, rather than staying under every one. The server lists a profile's jobs by state
  (`GET /api/profiles/{pid}/jobs?state=preview`), so a preview left open long ago is found too.
- **Settings rows: the name and help on the left, the control on the right** (#286): each setting stacked its title,
  a paragraph and then its control, so lists like the key labs ended two thirds of the way across their card. Now
  every setting on Settings, Sharing, Account and Admin is one row: its name, hint and ⓘ in the left 38%, its control
  beside them, one under the other when the row is under about 600 px wide. About this person's fields, each target,
  the profile's name, the calendar feed's and Export everything's choices, sharing with someone, the password, two
  factor and passkeys, offline records, requiring two-factor sign-in, the backup schedule and the sync defaults all
  take it. A table of many columns (reference ranges) goes under its name, and the tables of rows (names, milestones,
  workout rules) follow the width they have, not the screen's.
- **Upload: one drop target that starts at once, every stage in one card** (#281): Upload files asked for a zip, a
  folder or single files in three tabs, though the server recognises the format itself, then for a separate Upload
  button, and the job appeared in another card further down, with nothing scrolled or focused (on a phone, Save was two
  screens down). Now one drop target takes files or a folder, with **Choose files** and **Choose a folder** (files
  only on a phone or tablet), and what's chosen or dropped starts at once. The job runs in a card under it: what was
  sent, a stage line (**Sending → Unpacking → Recognising → Review → Saved**), one progress bar and a line saying
  what's happening, each stage said as it starts; when the review is ready, focus moves to it and its card is
  scrolled to the top. A Health Link and a connected source's first pull show the same card from Recognising on. The
  getting-started guide's step 2 has the same drop target, so an export goes from the guide to its review without
  leaving it. And files dropped anywhere on a page with the top bar show a veil naming the profile they'd go into
  (or why they can't: a profile you can only view, or offline); let go, they upload into that page's drop target, or
  into one in a dialog over the page, the records page drawing what's saved there in place. Nothing dropped is kept
  but on its way to the server. The service worker keeps the new script (`sanguity-shell-v12`).
- **Admin's accounts: badges and a ⋯ menu per row, and one danger zone** (#287): each account had up to five
  identical small buttons, three of them disabled on your own row, beside an "off" and a "2" in columns of their own,
  and deleting a profile sat under its Rename looking the same. Now each account is its name with badges (admin,
  two-factor, disabled) and the devices it's signed in on, and a ⋯ menu of what can be done to it, as Settings' rows
  have: Make or Remove admin, Reset password, Turn off two-factor sign-in, Disable or Enable, and Remove account. Your
  own row has none, as none of these can be done to your own account there. On a phone each value is under its
  column's name. Removing an account and deleting a profile are each a danger zone, a red-edged box after everything
  else in their card: the account or the profile, what goes and what stays, Export everything first for a profile, and
  its name typed exactly before the red button works. The server now checks an account's username too, as it checks
  a profile's name (`confirm_name` on `DELETE /api/users/{id}`).
- **Phone and watch setup as steps, with a live check for the first upload** (#284): the section was nine steps in a
  disclosure, 2,081 px tall on a phone, Android had one line, and only the secret could be copied, only right after
  it was made. Now an **iPhone | Android** switch (remembered) shows that phone's steps, a card each, numbered: get the
  app, the secret, the address, Health Auto Export's header, what it sends and when, a test upload. Every value has
  **Copy**, and the upload address, the secret and the header's value a **QR code** too, so a phone's camera takes the
  text to the phone the app is on. Above the steps a live check says **Waiting for the first upload…** (or "with the
  new secret") and, asking the server every few seconds while the section is in sight, turns to **Received just now ✓**
  when the upload arrives, said to a screen reader too. A new share link shows its QR code under it, so the person it's
  for can scan it there and then. The QR codes come from our own small encoder (`www/js/qr.js`: byte mode, error
  correction M, versions 1 to 10, the mask chosen by ISO/IEC 18004's penalty), no library, dark on white in both themes
  and in forced colours; `tests/test_qr.py` holds it to published vectors and an independent encoder's symbols and
  reads every length back.
- **The visit summary and share links: the options beside a live preview** (#288): the visit summary's preview came
  only with its Preview button, below the cards of choices, and a new share link's "Anyone who has
  this link can read…" sat under its whole form. At 1200 px and wider the summary's choices are on the left and its
  preview on the right, drawn again as each choice changes (a section ticked, the visit, a lab added, a question
  typed), with its length ("1 page") beside its heading; the Preview button is gone. A share link's choices sit beside
  what a holder will see, which stays in sight under the top bar as they scroll, with Make the link under it. On
  narrower screens each is one under the other, as before.
- **The clinician's share page: latest results first, history on demand, and print** (#289): a link with three
  sections over a year drew a table per lab, 5,025 px tall at 1400 px and over 12,000 on a phone, with labs by the
  report's raw names ("Automated Abs Neutrophil Cnt") and nothing to find a section by. Lab results is now one
  **Latest results** table: a row per test, under its panel, by the name the profile gives it, with its latest result
  and date, the range and flag printed on that report (▲ High, ▼ Low, in words), a sparkline and how many results
  there are; a test's name opens its history under it, and **Open every history** opens them all. A bar of the
  sections stays in view under the header and goes to each, and **Print** prints the records in light, without the
  bar or buttons, whatever the theme. The same link is 1,978 px at 1400 px and about 4,600 on a phone. Every view is
  still logged in the profile's activity.
- **First run: one name, a guide that keeps track, and sign-in in the new look** (#290): setup asked whose records the
  server keeps, then the getting-started guide opened on the same question, with the name prefilled and the step never
  marked done; with the default name it said "My records has records now", and on a phone its four steps wrapped into
  a 2×2 block. Now the name is asked once, in setup, and the guide opens at the first step not done (the first
  records, on a fresh install), the name step ticked and still there to rename the profile. Each step is ticked as its
  aim is met, the steps drawn as one line joined by a rule that's green past each step done, four across at 320 px
  too, and the guide's words no longer use the profile's name as a person. Sign-in and setup are on the app's
  stylesheet and components (the card, the large button and field) in place of a copy of their own, with the title in
  the serif, **Show** on every password field (hidden again as the form is sent, so a browser still saves it as a
  password), and a live count toward the minimum length under setup's password ("9 of 15", then "Long enough", said
  once), the minimum as the server is set up (`PASSWORD_MIN_LENGTH`).
- **One chart kit for Labs and Body and activity: time in two rows, one crosshair, keys that look like the marks**
  (#291): each drew its own axes, ticks and legends. Body and activity's tick rule put one "2026" under 20 months on
  All, and a zoomed lab chart had "Jul" and "Oct" across 930 px. Both now draw with `www/js/chartkit.js`. Its time
  axis has two rows: days over the month ("Sep 2026"), or months over the year. It takes as many ticks as fit, so a
  wider or zoomed chart gets more, and ten years read 2017 to 2026 in one row. Hovering or stepping through a chart
  puts the crosshair at that date on every chart of the tab, Body and activity's too. The tooltip sits at the top of
  the plot beside the crosshair, clear of the point under the pointer. A legend's key is drawn like its mark: a short
  line for a line, a dot for a reading, a ring for a visit's, a wash for a range. Each result's own range band, the
  ▲/▼/◆ marks, keyboard stepping, the Latest readout and Chart | Table are unchanged.
- **A chart's month no longer reads as a day** (#561): Costs' two charts, the Labs heatmap's axis and the workouts'
  calendar on a long period wrote September 2026 as "Sep 26". They now write "Sep ’26". Labs and Body and activity
  put the months over their years (#291).
- **A lab's panel: its results in the period, counted** (#296): a lab's name on its chart (and in the heatmap's table)
  opens a panel beside it with how many results the period holds, the first and the latest, the lowest and highest
  with their days, the median, how many sat inside their own printed range (and what share) and the latest that did,
  those outside it by ▲/▼, and the change from the first to the latest; with a strip of every result against its own
  stepped band, stepped through from the keyboard. Counts and positions only: no trend line and no word for whether
  it's good. The figures are those of the lab's table, and follow the period as it changes.
- **Labs compared within their own ranges, and before and after a milestone** (#297): Labs has a third view beside
  Chart and Heatmap, **Compare** (`#labs-compare`). Up to three labs share one axis, each result placed within its
  own printed range, 0% at its low limit and 100% at its high, so labs in different units need no second scale;
  each lab is its own line, dash and mark, with its latest (or the hovered date's) under its pick. Under it, each
  lab's median place before a milestone and from its day on, as a ring and a dot joined, with how many results each
  is of and the difference in points of the range: what the records hold, with no correlation figure and no word
  for whether it's good. Both have tables, step from the keyboard, follow the period and fit a phone.
- **A neutral reference band with its numbers, and lab charts that share one time axis** (#293): the band was the
  "good" green at 9% with dashed edges, which read as "healthy" and as a threshold, and the same green marks
  procedures and money elsewhere. It's now a wash of ink at 6% with solid hairline edges, on the Labs charts, a lab's
  panel strip and the Overview's sparklines, with its numbers at the right of the plot ("13.5–17.5 on report", or
  "from settings" for a range set there). Each lab chart has its unit over its value axis, five round numbers in
  place of four, and is 200–220 px tall; the charts share one time axis under the stack, kept at the foot of the
  window as they scroll, in place of one under each chart. The crosshair is still at one date on every chart.
- **One event track over the Labs charts, drawn once** (#294): milestones, procedures and imaging were drawn in every
  lab chart, their names overprinting each other, and the medications repeated under each one, names over their
  fills. Now one track sits over the charts and stays under the top bar as they scroll: milestones as flags with their
  names, procedures and imaging by their own shapes, names in up to three rows with lines down to their marks and
  "+3" where more share one, then the medications as spans, and the doses, journal and cycle rows when they're ticked.
  Each chart keeps only a faint line at each milestone. Hover it, or step through it with the arrow keys, for each
  event's name and date, and click or press Enter to open it; Chart | Table shows every event as a table.
- **Ten years drag smoothly** (#292): on ten years of watch data Body and activity drew a mark for every day and
  reading, 16,408 elements, and each frame of a drag took 75 ms on a desktop and a third of a second on a phone. A
  series with more points than its chart has pixels is now drawn with what each pixel shows: a line its first, lowest,
  highest and last point there, a band its lowest and highest, dots the lowest and highest in each half a dot's width
  and every flagged one, bars the tallest; on a phone the Labs heatmap's ten years of draws, narrower than a pixel
  each, a pixel's cell each, the result furthest outside its range. The charts are still SVG, and their tables,
  tooltips and keyboard steps read every point. A frame of a drag is 41 ms on Body and activity (70 ms on a phone) and
  154 ms at most on a phone (the heatmap), with a budget for it in the performance test (`pan_frame_ms`).
- **A chart dragged past its records springs back** (#382): dragging Labs' charts or heatmap or Body and activity too
  far, or swiping or shift-scrolling them, moved the period wholly past the first or last record, and the charts were
  left empty with nothing to drag back. Now a drag goes past the records by a quarter of the chart at most, harder the
  further it goes, and springs back when let go; zooming out stops at all of them. Dates typed in past the records
  still leave each chart a plot to drag back toward them and double-click, and above them "No lab draws in these
  dates" (or results, or readings) with **Back to** the period before and **Show all**.
- **Labs' charts stay under the pointer as they're dragged** (#895): what's over them grew during a drag and moved
  them down from under the pointer: the event track's names regrouped into a row more (30 px with text at 200% on a
  phone), and a font loading mid-drag redrew the period bar with its date boxes, a line more at 900 px with 150% text
  (50 px). The event track now keeps its rows through a drag, the period bar waits for the drag's end, and the chart
  dragged on Labs, its heatmap or Compare stays where it was on the screen through the drag and once it's drawn for
  its new dates, the window scrolled by whatever grew over it (the period bar turned to custom dates, Labs' head on a
  phone), at the page's top too.
- **A scroll you make around a chart's gesture is yours** (#985): #895 kept the chart dragged where it was on the
  screen, and so it scrolled back the page scrolled straight after: a zoom with the wheel then a scroll of the page
  went back to where it was, a drag past the records' end then a scroll didn't scroll at all, and on a phone a pan
  then a swipe lost most of it. Only what grows or shrinks over the chart is made up for now, by the chart's place in
  the page, so a scroll of yours stays.
- **A chart dragged past its records' end no longer jumps as it springs back** (#985): its last frame drew the view
  for its new dates a frame before its charts were drawn, so for a frame the charts below the first were 45 px lower
  (more with larger text, the page scrolled up at its foot) and back, a visible jump on a slow phone.
- **Body and Labs on a phone: the charts start on the first screen** (#615): the top took three or four rows before
  any record, and Labs put its whole list of labs above the charts. On a phone the period now sits in one row with
  Labs' Chart | Heatmap and **Show**, which opens what the charts also show, the legend and the ⓘ under the row.
  Body's sections are one row that scrolls sideways, with the source line small under it, and a section's tiles one
  row too where they don't fit. Labs' list is folded under **Choose labs (6)**, the charts first. A card's title goes
  over its Chart | Table instead of wrapping beside it, and chart cards have less padding. Body's tiles say a change
  as "−5.3 lb this period", without the ▲/▼ that mark a result's own flags. Wider screens are as they were.
- **One sparkline, scaled to the reference band** (#299): the Overview, the visit summary and a share link's page
  each drew their own. The summary's and the share page's scaled each line to its own values, so two results always
  drew a full-height diagonal and Creatinine −0.03 looked the same as Platelets −15; the Overview's band filled the
  whole height. Now one sparkline in the chart kit draws all three, and the visit summary's PDF the same way: the
  band (each result's own range) is the middle 60% of the height, widened for a value outside it, so a change reads
  by its size against the range. With fewer than three results there's no line, only the latest result's mark
  against its band. The latest is a dot, or ▲/▼ in red when it's out of range, never stretched with the box. The
  summary no longer prints this visit's date in the out-of-range red.
- **Body and activity's charts, each in the form that reads** (#298): the day's low–high heart rate, 50 to 150 bpm, filled
  the plot and left resting heart rate a few pixels; resting heart rate is now on its own scale, each day a dot under its
  average, and **Show the day's average and low–high** adds those back, remembered. Body fat and lean mass were joined
  reading to reading in a sawtooth; they're dots under a 14-day average, as weight is. Steps are a pale tint under the
  ink of their average, with a target of your own for steps a day as a line (Settings → About this person, #234, and in
  the visit summary's targets). Over 150 days sleep is a weekly line of the hours asleep, each stage's share a thin strip
  under it, in place of about 500 stacked bars; shorter periods keep a bar a night, with 2 px between bars and between
  a night's stages. The milestones are a faint line in each chart, named once over the first, not over every chart.
  The tiles say a change as "↓ 5.3 lb this period", "↑ 398 vs previous period" or "no change", never ▲/▼, which mark a
  result's own flags. With no height on file, the weight card says how to get each weight's BMI in one line, without
  an empty BMI heading.
- **The Overview's tiles say a change as Body's do** (#623): a key lab's change since the result before ("▲ +0.1"),
  the weight's since the first milestone and the watch's against the 4 weeks before were marked with ▲ and ▼, which
  mark a result's own flags above or below its range. They now say "↑ 0.1", "↓ 4.3 lb since diagnosis" or "no change",
  as Body and activity's tiles do (#298).
- **An overview strip to move the period** (#295): over ten years, eight routine years took most of the width, moving
  through time was explained only in hints ("Drag any chart sideways…"), double-click to reset was invisible, and
  nothing showed the period had been changed. Labs, Body and activity and the Timeline now have a 40 px strip under
  the period bar: how many lab results, readings or records each stretch holds across every year, the milestones as
  flags, and the period as a window. Drag its middle to move it, an edge to stretch it, press beside it to bring it
  there, or pick a milestone's flag for "Since" it; for the keyboard its edges are two sliders, a day a step. Each
  milestone is a "Since …" preset of its own, a **Reset** chip shows whenever the period is custom (in place of
  Clear dates), and the hints are gone. On a phone the strip sits in the charts' header, beside Show or the period
  where there's room.
- **A lab chart's header in three lines on a phone** (#621): it took five before its plot: the name, the unit and
  counts, "What is this test?", the Latest reading, then Chart | Table and ✕ on a row of their own. Now Chart | Table
  and ✕ sit at the end of the name's line (together under a name too long to share it), the unit and counts are one
  muted line with a "?" for What is this test?, and Latest follows. Wider screens are as they were.
- **On a phone, Tab follows a lab chart's header as it's shown** (#634): since #621 the "?" is on the line under Chart
  | Table and ✕, but Tab reached it first. Now Tab goes from the name and ✎ to Chart | Table and ✕, then the "?", then
  the chart; wider screens keep their one line's order.
- **A PDF on a phone opens in its PDF app, not an empty box** (#636): Chrome on Android can't show a PDF inside a page, so a
  document's drawer showed "This content is blocked" where the PDF should be. Where the browser says so
  (`navigator.pdfViewerEnabled`), the drawer shows the document as a card with **Open** first and **Download**.
- **Larger text on a phone: the tabs, the profile's name and Labs' chart labels fit** (#622): with text at 200% at
  360 px the tab bar's names ran into each other ("OverviewBody"), the profile menu showed "My r…", and a lab chart's
  numbers, unit, band and time labels fell outside it. Now a tab whose name doesn't fit its place shows its icon alone
  (its name still its link's), a profile name with too little room on the top bar's row goes to a row of its own under
  it, and Labs' charts, their time axis and the event track make their gutters, rows and offsets as large as the text
  (WCAG 1.4.4). The usual size is as it was, the profile's caret 4 px nearer its name.
- **The Labs heatmap on the chart kit** (#300): "in range" was a grey (#f0efec) so near the card's white that it read
  as no result; it's now a grey that reads as a result in both themes, the out-of-range steps further from it. A panel
  with one row on the heatmap goes under Other, the hint says the columns are draw days side by side however far apart
  in time, and each row ends with how many of its results in the period are outside their range (its table has the
  same, as a column). Its time axis is the kit's, months over their years, each tick at the first draw on or after it.
  Where ten years leave its columns under a pixel (a phone), each row is one shape per colour, the pointer's pixel
  finding its result: a frame of a drag there is about a third of what it was, and its budget is back to 250 ms.
- **Larger text: the Labs heatmap's labels fit** (#633): with text at 200% at 360 px its lab names and its axis
  ("Draw date", the months) fell outside it. Its names' column, rows and the lines over them now grow with the text,
  the names cut to fit as measured, and its labels stay inside it (WCAG 1.4.4).
- **Charts on share links and in the visit summary** (#302): a clinician opening a share link got tables only, up to
  226 rows a test over ten years. Now each test's history opens with a chart over its table, drawn by the chart kit:
  each result's own reference range as the band, with its numbers, a dot a result and ▲/▼/◆ for one out of range,
  the time axis, and a mouse's tooltip on each mark. The visit summary's trends have a chart each under their table,
  in the preview and the PDF (where a triangle up or down stands in for ▲/▼, and a line under them says so). Printed,
  a history's chart sits beside its table's first rows, in the light theme whatever the screen's, ink on white, never
  colour alone. They show only what the link
  or summary already holds, and the summary leaves its charts out rather than push a section off its two pages.
- **The Timeline and Costs on the chart kit** (#300): Costs stacked your share on top of what insurance paid, so a
  month's share of $50 was a sliver on a $30K bar. The claims chart is now two plots over one time axis: your share by
  month on a scale of its own, and under it what insurance paid in grey, for context; the running totals use the same
  axis (months over their years), both step from the keyboard, and the ranked bars' notes are in ink. The Timeline
  draws marks within 6 px as one with how many it holds (its tip lists them, a click zooms in), keeps the ▲ for a lab
  day out of range, draws no lane for a kind with nothing in the dates (a line under the chart names them), and names
  its milestones once over the lanes with a faint line at each, as Labs and Body do. Ten years on the Timeline went
  from 10,903 elements to 5,551. The Medications tab's lane uses the same axis.
- **The Timeline's drag moves the overview strip as it goes** (#631): dragging, pinching or scrolling the Timeline
  moved the strip's window only when the gesture ended, and redrew ten years at about 20 frames a second. It now moves
  through the same code as Labs and Body (with their rubber band at the records' ends), the lanes and the strip's
  window following each frame (17 ms on ten years) and the list once it's let go.
- **Larger text: the Timeline's, Costs' and the event track's labels fit** (#633): with text at 200% on a phone the
  Timeline's lane and medication names ran into each other, Costs' "$10K"–"$30K" fell outside its chart, and the
  rows under Labs' event track (journal, mood, cycle, doses, medications) kept fixed heights. Their gutters, rows and
  offsets now grow with the text; the Timeline's lane names go over their lanes where a gutter would take too much of
  a phone's width, and the event track's row names over their rows where they don't fit beside them (WCAG 1.4.4).
- **Larger text: a child's growth charts' labels fit** (#709): with text at 200% on a phone, Body and activity's
  growth charts cut their values at the left ("120" as ".20"), their percentile names ran out at the right and over
  each other, and the age axis's numbers and title overlapped. Their gutters, the rows under the plot and the space
  between the percentile names now grow with the text, and the plot is as tall as its names need (WCAG 1.4.4). As
  usual, the names are 14 px apart where the curves end close together (they were 10, and touched).
- **Larger text: the overview strip's dates fit** (#641): with text at 200% on a phone the strip's years ran over its
  bars, its milestone flags and its window's grips, and out past its foot. Its row of dates now grows with the text,
  the strip with it (40 px as usual, 55 at 200%), the grips stay over the bars, and its dates keep inside the window's
  edges on Labs, Body and activity and the Timeline (WCAG 1.4.4). A year too near the strip's end to fit after its
  tick is set back over it rather than left out (ten years at 200%: "2020 2025", not "2020" alone). As usual its bars
  are 3 px shorter, so a month's "p" no longer touches the window's edge.
- **Glucose by time of day: a 24-hour profile** (#303): over ten years the daily glucose chart was noise. The glucose
  card on Body and activity now shows, under time in ranges, where the period's CGM readings were at each hour of the
  day: their median as a line in the 25th–75th and 5th–95th percentile bands, over the standard 70–180 mg/dL range as
  the neutral band, with its table an hour a row, an hour's readout from the keyboard, mmol/L with the SI choice, and
  its labels inside it with larger text on a phone. The watch receiver keeps each CGM day's hours (each hour's count of
  readings and their percentiles, about 600 bytes a day) beside its days, made from the readings it already keeps, so
  a receiver from before writes its summary again once, on start; an Apple Health export's CGM days have them too. The
  page works the period's out from the days', within 3 mg/dL of every reading's on the test's fortnight. Days
  summarised before this say so. Share links, the visit summary and the FHIR export leave them out.
- **The visit summary's charts say where a range from Settings is one** (#649): a result whose report gives no range
  is judged against a range set in Settings, and the trends' charts and sparklines drew that band and flagged results
  against it as if it were the report's own: the band read "30–100", the PDF's note "each result's own reference
  range", and the table's Then carried no flag while its chart had ▼. Now the band's end says "30–100 from settings"
  in the preview and the PDF (just "from settings" where there's no room for both), the PDF's note says so, each mark
  flagged against it says "(range from settings)", and Then is flagged in words as Now is, so the chart, the
  sparkline, the tables and the PDF flag the same results. A report's range and the same numbers from Settings are
  two steps of the band, each said as what it is.
- **A share link's targets say they hold steps, and no line holds an issue number** (#650): since #298 a steps target
  sent each day's count from the phone in "Your targets for home readings", whose line on the share form named only
  readings at home. The line now names the days of steps counted by the phone, as the visit summary's targets block
  does, and the Lab results line no longer ends "(#302)".
- **Chart labels readable in forced colours against the opposite theme** (#657): with the system on a dark contrast
  theme and the app on light (or the reverse), the Labs heatmap's lab and panel names, Costs' running totals' end
  labels, the medication names on the Timeline and the Medications tab, and Compare's names kept the app's ink, about
  2.3:1 or less against the system's background, and the heatmap's date axis kept the app's background under the
  system's text, a blank bar. They're in the system's text colour on its background now, both ways.
- **A target of your own readable in forced colours against the opposite theme** (#729): on Body and activity's
  charts, "Your target" and its dashed edges kept the app's ink (2.27:1 and 1.82:1 against the system's background),
  the label legible only through its halo. Both are in the system's text colour now, both ways; and the check of
  every chart's text in forced colours now covers Body and activity, the glucose profile, a lab's panel, a share
  link's page and the visit summary's preview too.
- **Sparklines keep their latest result in forced colours against the opposite theme** (#728): a share link's Trend
  column and the visit summary's trends drew their latest result's dot in the app's ink, 1.18:1 against the system's
  background, so the dot was lost; their line was 2.84:1 and a red ▲ 2.46:1 with the system light. A sparkline's
  line, latest dot and ▲ or ▼ are in the system's text colour now, on the Overview's tiles too.
- **Everything Body and activity draws in ink is readable in forced colours against the opposite theme** (#975):
  past its target (#729), the tab kept the app's ink for the steps' average line (1.18:1 against the system's
  background), the day's heart rate, clinic and meter readings, a target's band, BMI's categories, the stays, the
  dots' rims, a child's growth curves and their legend keys. They're all in the system's colours now, both ways.
- **Labs' reference bands and hospital stays show in forced colours against the opposite theme** (#983): both were
  a light wash of the app's ink, which vanished on the system's black. They're a wash of the system's text colour
  now, both ways, on Labs' charts and their legend, Compare and a lab's panel; a stay's on the Timeline and Costs too.
- **Body and activity's steps and sleep stages stand out in forced colours** (#984): the steps' pale bars were about
  1.5:1 against the system's background, sleep's deep stage 2.5:1 on black and the dark theme's 1.8:1 on white. In
  forced colours the steps' bars are at full strength, and sleep's stages, the workout calendar's and glucose's lows
  are steps of one blue towards the system's text, each 3:1 or more on its background, either theme; gridlines and
  the calendar's days with no workout are a share of the system's text.
- **A chart's value axis says each gridline's number as it is** (#654): Body and activity rounded its gridlines'
  labels to whole numbers, so where the gridlines were 2.5 apart Steps said "3k" and "8k" for 2,500 and 7,500, Weight
  "177" for both 176.5 and 177 lb, and blood oxygen "93%" for 92.5%; Costs' running totals said "$3K" for $2,500, and
  a Labs chart "138" for 137.5 mmol/L of sodium. Each label is now its number with the decimals its step needs
  ("2.5k", "176.5", "$2.5K", "92.5%"), and Body's charts make room for them beside the plot.
- **Body's two options keep focus, and larger text fits the workouts' calendar and the Overview's lab names** (#655):
  Space on "Show lab glucose results alongside" or "Show the WHO's categories for adults" drew Body and activity
  again with focus dropped to the top of the page; it stays on the option now. With text at 200% on a phone the
  workouts' calendar's months fell outside it and into each other, and on All its weeks ran past its right edge (a
  phone's last months cut off, and ten years' last four at 1400 px); its weeks now share the room there is, its
  names and their room grow with the text, and a month is named every 2, 3, 6 or 12 months as the names fit (WCAG
  1.4.4). On the Overview a key lab's "?" covered part of its name with larger text (six names at 360 px and 200%);
  a name keeps to its tile's room, a word too long for it broken.
- **Body fat's and lean mass's charts reach every reading** (#659): since #298 their charts counted and stepped
  through the points of their 14-day average, which needs three readings in 14 days, so a screen reader heard
  "Body fat: 267 readings from Apr 3, 2025" for the demo's 271 from Mar 29, and the arrow keys never reached the
  first readings or the first two after a gap (9 of 1,633 on ten years), while the tile and the table counted them
  all. They count and step through their readings again, and every Body chart now names the points it steps through.
- **Larger text: chips wrap inside their cards** (#647): with text at 130% or more on a phone, Body and activity's
  "Show the day's average and low–high", "Show the WHO's categories for adults" and "Show lab glucose results
  alongside" ran past their cards (to 549 px at 360 px with 200% text), and Labs' "Procedures & imaging" past the
  screen, so the page scrolled sideways and took the tab bar's last tabs off it. An on/off chip's words now wrap inside
  it, its corners rounded where they do rather than a pill's ends (WCAG 1.4.4, 1.4.10).
- **The overview strip counts Labs' results, keeps every Since button in reach, and lets a phone scroll** (#656): on
  Labs the strip counted each draw's reports, not its results (the demo's busiest week said 12 lab results for 43; All
  100 for 442), in its bars and its tip; it now counts the results Labs charts. The "Since" buttons that don't fit the
  period's row beside More… go into More… under "Since a milestone" again, rather than being cut off or hidden past
  the row's end (one picked there is named on More…). And on a phone a scroll that started on the strip beside its
  window moved the period there: the window now goes where it's pressed as it's let go or dragged, and a scroll the
  browser takes leaves the period as it was.
- **A phone's period pill fits the screen** (#658): it never shrank, so a long milestone's name ("Since end of
  treatment" with 200% text, or a name over about 30 characters as usual) made the page wider than the screen, its
  caret off it and the tab bar's last tabs with it. The pill now shrinks to its row, its words wrapping to two lines
  and then cut with "…", its name the whole period (WCAG 1.4.10).
- **What has focus on Labs stays clear of the event track and the time axis** (#651): on a short window (a phone on
  its side, a desktop window 500 px tall) the event track stayed pinned 55 px down, where the top bar had been before
  it scrolled away, over the ✕, Chart, Table and names that Shift+Tab gave focus to; and with text at 200% the stack's
  time axis, 78 px tall, covered what took focus at the foot of the window. The track now sticks at the top where the
  bar scrolls away, and only where a chart still fits whole between it and the axis; the page keeps what has focus
  clear of the axis by the axis's own height (WCAG 2.4.11). With text at 200% the lab list's Clear and Defaults wrap
  inside it rather than run under the track.
- **Focus stays on a chart as it's drawn anew, and goes to the lab a panel charts** (#652): a chart that had focus
  lost it to the page when it was drawn again, on a resize, a phone turned or the records changing, on Labs, Compare,
  Body and activity and Costs: each chart is now a tab stop with its name from the moment it's made, so focus is given
  to the new one. A lab's panel's **Chart these results** and **Show them as a table** closed the drawer and left
  focus nowhere; focus now goes to the lab's chart, or to its name over its table, and a screen reader is told
  ("Hemoglobin charted on Labs.").
- **Focus stays on a lab panel's strip as the panel's drawn anew, and the heatmap says how it's read** (#712): the
  strip of a lab's results in its panel got its tab stop and name a moment after it was made, so on a resize focus on
  it went to the drawer's Close; it now has both from the start, as the charts have (#652). The heatmap's grid, one
  picture with no tab stop, now says in its name that Table, beside Grid, shows every result as a table.
- **Compare's before and after no longer pair a median value with a place it doesn't have** (#653): each side's
  median value and median place were worked out apart and said as one ("12.85 g/dL, −14% of its range"); where a
  lab's range changed within that side, the value wasn't at that place in either range (12.85 is −16% of 12–16 and
  +21% of 13.5–17.5). They're said as one only where the side's results have one range, and otherwise as two figures
  ("12.85 g/dL; median place −14% of each result's own range"), in the table and the tooltip.
- **A tap on the overview strip on a phone moves the window and nothing else** (#726): a finger's tap moved the period
  as it was let go, so the pill's words and Reset changed and the rows under the strip moved, and the browser then
  sent the tap's click to the same point, on whatever was there now: Labs switched to its heatmap or Compare or opened
  Show, Body and activity opened Show, the Timeline opened the period's sheet or Reset undid the move, and a
  milestone's flag the same (83 of 108 taps in the new check, at 360 and 412 px with the usual text and 200%). The
  strip now takes that click itself, the first within 600 ms unless another press comes first (WCAG 3.2.2).
- **A lab's table on Labs, and a chart from a lab's panel, stay clear of the event track and the time axis** (#723):
  the event track stayed pinned wherever a chart fitted under it, though a lab shown as a table is taller (320 px to a
  chart's 212): at 1400×450, 720×450 (a 1440×900 laptop at 200% zoom) or a phone on its side, a table given focus
  was partly under the track or the stack's axis. The track is now pinned only where the tallest that takes focus in
  the stack, a table too, fits whole between them. And the first time Labs' charts were drawn in a page, after opening
  Labs on Heatmap or Compare, the axis's height was set only after Chart these results had brought the chart into
  view, so with text at 200% the chart went under the axis; it's set as the axis is drawn (WCAG 2.4.11).
- **A period's button pressed by keyboard keeps focus** (#724): All, 5y to 30d and each Since button, pressed by
  Enter or Space on Labs, Body and activity, the Timeline or Costs, drew the period's row again and dropped focus to
  the page, so the next Tab started again at All. Focus stays on the button pressed, or goes to More… where its
  milestone has gone in there.
- **The drawer over the page keeps focus in it** (#725): from 700 to 1200 px wide, and with the wider panel at any
  width, the drawer sat over the page without being modal, so Tab from its last control went on to the top bar's
  tabs, Search and Add, the period's buttons, Labs' options and more, all hidden under it (a lab's panel opens there
  too). Wherever it's over the page it's now modal, as a phone's sheet is: Tab and a screen reader stay in it, the page
  behind is dimmed and out of reach, and Escape closes it with focus back on what opened it. Docked beside the page at
  1200 px and wider, it's as before. A click on the page beside it closes it, focus back where it was opened.
- **The drawer over the page shows a lab panel's readout, keeps what's typed in it, and charts its lab** (#755): since
  it became modal (#725) a lab panel's strip, by hover or by the arrow keys, rang a point and showed no value, the
  readout left under the drawer (at 768 to 1199 px, the wider panel at any width, and a phone's sheet, where it never
  showed); it now shows over the drawer and the sheet. Selecting words in the drawer with the mouse let go past its
  edge closed it, a half-written journal note or a new title gone with it, nothing asked, and so did a plain click
  beside it with a note typed: a click beside it now closes it only when the press started there too, and never while
  a form in it holds words typed and not saved (✕ and Escape still do). And the panel left out Chart these results
  on Labs, the chart being beside it, though under the drawer it's out of reach: it's left out only where the drawer
  is docked beside the page.
- **The visit summary says where a flag is judged against a range from Settings, when later results have the
  report's** (#717): Folate 4 typed with no range and 5–20 in Settings, then 6 and 7 with the report's 3–17, showed
  Then "4 ▼ Low" beside the row's only range, 3–17, which 4 is inside; the chart labelled only its end's 3–17, its ▼
  under an unlabelled step; and the PDF's notes said the flags were against each report's range. A Then or Now flagged
  against a range from Settings now says so in its cell ("4 ▼ Low (settings range 5–20)"), every step of a chart's band
  that's from Settings is labelled, not only its end's, and both of the PDF's notes say a flag may be against a range
  from Settings.
- **A value given as "<5" isn't treated as 5** (#718): in the visit summary a C-Reactive Protein result of "<5" was
  titled "5 mg/L" on its chart, and "<5" then 6 gave a change of "+1" in the preview and the PDF; a key lab's tile on
  the Overview worked out its change the same way ("↑ 1"). The chart's marks now say the value as given ("<5 mg/L"),
  and no change is worked out from or to a value given as a bound: the summary says "not worked out" (the PDF says why
  under its table) and the tile "change not worked out", as a lab's panel does.
- **A share link's targets line names what a CGM target sends** (#719): with only "Your targets for home readings"
  ticked, a CGM target sent the share of its readings in, below and above the person's own range and, beside it, the
  share in the standard published range (70–180 mg/dL), while the section's line on the share form and the link's page
  named only how many readings at home or days of steps were above or below a target. The line now names both.
- **What has focus on Body and activity stays in sight as its charts are drawn** (#720): its charts are drawn a frame
  after the tab, and the page looked at what had focus while they were still placeholders 150 px tall. As they took
  their heights, a chart with focus when the window was resized or the records changed (Heart rate, HRV, Sleep and
  Steps on the demo, and every card under them) went down out of the window, and "Show the day's average and
  low–high" or "Show lab glucose results alongside", pressed, went under the window's foot or the phone's tab bar.
  Once the charts are drawn it goes back where it was, wholly in sight; Chart | Table and Show more do the same (WCAG
  2.4.11).
- **A control on Body and activity stays where it was as the tab's drawn again** (#766): pressed, "Show the day's
  average and low–high" was brought into sight while the charts were still placeholders, so it went to the window's
  foot (346 px down on ten years at 412 px), its focus ring under the phone's tab bar, and stayed there, or showed there
  for a frame; Chart | Table was left 14 to 220 px lower where the charts above it had grown. Each now stays where it
  was, as it's pressed and once the charts are drawn, brought into sight only if it isn't.
- **Body and activity's All holds every reading, and its weekly charts count weeks** (#721): All began at the phone's
  or scale's first day, so a weight or vitals taken at a visit before it were on 2 years and not on All: on the demo
  the Nov 2024 clinic weight (Weight 271 readings for 272, its change ↓ 6.3 lb for 5.3) and the Jan 2025 visit's blood
  pressure, temperature, oxygen and breathing rate (the blood pressure tile 164 for 165), and the overview strip drew
  that weight outside the window. All now spans every reading Body draws, the visits', the glucose meter's and
  workouts among them, with the first and last weeks' averages (a week of Sleep or Steps was missing where the phone
  began on a weekend), and lab glucose when it's shown. A chart of weekly averages named its points "readings"
  ("Blood pressure, home readings by week: 24 readings" beside the tile's 165; ten years 601 for 1,477): it now says
  "20 weeks of home readings (161 readings) and 4 readings at visits", as its table and tile count them (Blood
  oxygen's weekly chart said "20 week or readings").
- **Larger text: a tile's words stay inside it** (#722): with text at 200% on a phone a tile's value and its unit had
  no break between them, so the tile laid its words out at their width: Body and activity's "126/77 mmHg" ran 59 px
  past its tile at 360 px, under the next one, its "Blood pressure" and "165 readings · latest at…" cut with it, and
  Workouts' "sessions"; on the Overview a key lab's "mmol/L" ran past the screen's edge, and at 320 px eight tiles'
  units and dates ran out of them. The unit now goes under its value where both don't fit, and a tile takes a row of
  its own where two would be narrower than its words (one at 320 to 375 px with text at 200%; two as before at the
  usual size, and at 412 px). Body's sideways row of tiles keeps each as wide as its words (WCAG 1.4.4).
- **One set of weights: a scale's reading Body leaves out is left out everywhere, and said** (#754): Body and activity
  left out a scale's weight more than 12% from the median of the weights within 90 days of it (a profile's weight typed
  into another app), but the Overview's Weight tile and sparkline, the overview strip, and the visit summary's and share
  links' BMI and weight target read every one: with 141.0 lb on Nov 15 after 177.4 on Nov 12, the Overview said "141.0
  lb, ↓ 40.7 lb since diagnosis · Nov 15" and its sparkline dived while Body said 177.4 lb to Nov 12, and the BMI
  section listed a BMI of 20.2 from it. The rule is now applied where the weight series is made, and the server applies
  the same rule to what the summary and share links send, so every place has the same weights. Body's weight card says
  how many were left out in the period, which and why, and the summary's and a link's BMI and target sections how many
  and why.
- **A weight typed in, or a child's, is never left out; a period reaches every weight's day** (#783): #754's rule left
  out any weight more than 12% from the median of those around it, so a baby's 20 weekly weights typed in at home were
  14 left out: the visit summary listed 6 and called the rest "from the smart scale", the Overview said 13.0 lb on Sep
  30 for his latest 15.7 lb on Nov 11, and his last six were on no period, All among them. A parent's or person's own
  typed weights were judged the same way. Now the rule is only for a scale's readings: never a weight typed in on
  Sources, nor one taken before 18 (by About this person's birth date; growth charts are how a child's are read), though
  both count among the others. Weights typed in are said as typed in on Body's card, its table and readouts, the growth
  charts, and the summary's and share links' rows. Body's All and the period ending at the latest record reach every
  reading's day, those left out among them, so Body and the summary say the same count, and the Overview's Weight tile
  says how many of the year's were left out. A profile with weights typed in and no records has a period again (its All
  stopped the page). Weights typed in before this are marked once at start-up.
- **Settings' Start from a condition shown on a phone**: the records bar's rule hiding its period buttons on a phone (#277)
  hid Settings' condition presets too, which share their id; it's now for the bar's alone.
- **Larger text: every grid of tiles keeps its words inside, at every width** (#753): #722's floor held only on a
  phone's tiles, so with text at 200% Costs' More figures ran "$85,758" under the Claims tile at 360 px (they stayed
  two a row) and cut What you paid's "$4,681" at 700 to 900 px and on a phone held sideways, Body and activity's
  "126/77" ran under the Glucose tile at 768 to 1100 px, and Settings' key-lab preview ran Magnesium's "▲ High" 68 px
  out of its tile. Every grid of tiles, the Overview's, Body's, Costs', Settings' previews and an import's review,
  now has one rule: its columns never narrower than its words in em, so it takes fewer as text grows, and never wider
  than the grid (an import's tiles no longer widen its card at 320 px). At the usual size nothing moves (WCAG 1.4.4).
- **One rule for a result's range and flag, said the same way in every chart, table and PDF** (#752): how a flag was
  worked out from a range, how a band was drawn and what a cell said differed from page to page. Lipase typed "<15"
  against 15–60 from Settings was unflagged everywhere and missing from Out of range (every "<15" is below 15); a
  report's 3.5–5.1 ran on as a band under the later 3.4 and 5.3, which had no range, labelled "on report"; and
  Magnesium's Then "1.6 ▼ Low", flagged against its report's 1.7–2.4, sat beside the row's only range, 1.5–2.5 from
  Settings, which 1.6 is inside, its report's range said nowhere. Now one rule works out every flag from a range (the
  importers', a range from Settings, and a report's range with no flag on it, on Labs, the heatmap, the Overview,
  Compare, the lab panel, share links and the visit summary): a value given as a bound is flagged where every value it
  stands for is past the range. A band has a step only under the results with that range, each said with its source
  ("3.5–5.1 on report", "5–20 from settings"), in Labs' charts, share links and the summary's preview and PDF. A Then
  judged against a range other than its row's says it ("1.6 ▼ Low (report range 1.7–2.4)", "150 (no range given)"),
  and the summary's notes, now under its tables in the preview as in the PDF, say what flags are judged against.
  Compare places a value given as a bound as one ("<0%") and leaves it out of a median, saying so.
- **The visit summary and share links keep every result: a copy's range and flag, and a lab's other unit** (#781):
  where one result came twice (typed in with no range, then a portal's with 3.5–5.1 and Low), the summary and a share
  link kept the first copy, so Potassium 3.2 had no Low and no out-of-range row there while Labs showed it; after Same
  result every page showed only that copy. And of a lab in two units they kept only the latest result's unit: Glucose
  3.1 mmol/L Low was in no out-of-range row or trend, and a share link sent only the 92 mg/dL. Now a result that came
  twice is one with any range and flag either copy has (the kept copy's own first, a flag only beside the range it was
  given against), naming both sources, in the summary, its PDF and share links and, once linked as the same result, on
  every page and in the drawer's row, a range in another unit given in the kept copy's by the exact change of prefix.
  A lab in two units is a row in each, as Labs keeps it (#438), never a result left out.
- **A click beside the drawer keeps a half-filled form, words typed or not** (#784): over the page (768 to 1199 px,
  the wider panel at any width) a click on the dimmed page beside the drawer kept it open only while a text box or a
  note held words typed, so it closed on a dose set to Skipped at 07:15, a new reminder's time or days, a journal
  entry's mood, severity, date, medication, place on the body or photo, Fix date's new date and Change category's
  choice or ticks, and they were gone, nothing asked. The drawer's forms are now read as they're drawn, and while any
  field differs from that the click does nothing (✕ and Escape still close it); with nothing changed it closes it as
  before.
- **Above 700 px the profile's name keeps its place in the top bar** (#785): on a tablet, a phone held sideways or
  with larger text, every tab went under More, which named the tab shown, and the profile's name took all the
  squeeze: on Body and activity none of it showed at 701 px ("owner ⌄" alone) and little up to 768, and with text at
  200% none from 701 to 1024 px, where "Sanguity" was drawn over the role. Now, with less than 6 em for the name (or
  its whole length), its role, the brand's word and More's name for the tab shown make way in turn, each still said to
  a screen reader, and given back where there's room; if that's not enough the name takes a row of its own under the
  bar, as on a phone (#622). Nothing on the bar overlaps (WCAG 1.4.4).
- **A click beside the drawer keeps a removal too: a reminder's time, a journal photo** (#811): #784's guard compared
  only the fields still in the drawer's forms, so after Remove on a reminder's second time or a journal entry's photo
  (the other photo drawn again in its place, its words alike) a click on the dimmed page beside the drawer closed it,
  nothing asked, and the reminder kept both times and the entry its photo. And a photo added and removed again kept the
  drawer open, though nothing was left to save. Each form is now compared whole with how it was drawn, which photos it
  has included, so a field or row removed is a change and a change undone isn't; a photo still being sent counts.
- **Removing a reminder's time leaves focus on the next one** (#830): Remove time 2 pressed from the keyboard took
  the row away and left focus on the page; it goes to the next time's field now, or the one before for the last. The
  times left are named by their place again ("Time 2" was said twice once a time after a removed one was added).
- **Fix date's date-and-time box shows focus on its calendar button** (#831): Shift+Tab onto the button at the end
  of Fix date's box showed no focus at all, as date and time boxes did before #202's ring; it has the ring now.
- **On a phone, the profile's name keeps its floor as the text size changes** (#832): at 360 px, with text made
  larger from 130% to 150% while a page was open, "Sam Okafor-Lindqvist" read "Sam Oka…", 114 px of its 126 px floor,
  and didn't move to a row of its own: the top bar is fitted again when something in it changes width, and nothing
  did. It's fitted again as the name's own size changes too, so the name keeps 6 em on the bar's row or takes its own,
  as #622 and #785 have it; at the usual text size nothing moves.
- **A range printed "<5" leaves 5 out of it** (#780): the CSV, PDF and FHIR importers read "<5" as a high of 5, the
  same as "<=5", so a C-Reactive Protein of 5 against its report's "<5", an LDL of 100 against "<100" and an eGFR of
  60 against ">60" were shown in range, said "≤ 5", "≤ 100" and "≥ 60" on Labs, the Overview, share links and the
  visit summary, while the drawer showed the report's "<5" beside the unflagged 5; the FHIR export wrote "<5" as a
  high of 5, which FHIR reads as included. Now each result keeps whether its one-sided range includes its edge, from
  every importer that reads one (CSV and typed-in results, PDF reports, FHIR, C-CDA, CareSpace and MyChart, by the
  range as printed) through storage and the FHIR export (a limit left out is in its text alone), and the one flag
  rule honours it: 5 is high against "<5" and in range against "<=5", 60 low against ">60". The range is said as
  printed, "< 5" and "≤ 5", and "<5" and "≤ 5" are two steps of a chart's band. Results imported before this keep
  their ranges as they were read.
- **Every view reads a result's flag and range from one place: the Timeline's counts, the drawer, the heatmap,
  "Reported … ref"** (#782): places #752's rule didn't reach. A lab day's Timeline badge gave the count its importer
  stored ("3 out of range" under a line saying 4), and the drawer flagged a row only by the report or by the result
  with the row's own name, so a value flagged against a range from Settings ("Glucose <3.0", ▼ Low on Labs) went
  unflagged and uncounted, and a report's "Glucose" (Labs' "Glucose, Blood") 120 against its own 70 - 99 was never
  flagged. Now the badge, the line over the list, a search's counts and the drawer all count the flags Labs shows;
  each drawer row is matched to the result it is (the server names its series, as the same results are matched), so
  it shows Labs' flag, links to its chart and is converted with it, and a value flagged against a range from Settings
  says that range under it ("(settings range 3.9–5.5)"). The heatmap reads a flag before a range: a report's Low with
  no range printed was a grey "no range" cell counted 0, it's now a cell below the range with its ▼, counted.
  "Reported … ref" beside a converted value says its report's range only, as Labs says it ("ref ≤ 100", not "ref –100";
  no longer a range from Settings as if the report gave it).
- **A result's range keeps its edge when it came twice, and a report's own flag is never dropped** (#780, #781, #782):
  one result from two sources, a portal's with its report's "<5" and a spreadsheet's with no range, was one in the
  visit summary and share links (and, once linked as the same result, on every page and in the drawer) with "≤ 5",
  so 5 was in range; now the range keeps whether 5 is in it, in another unit too (a "<40" ng/L kept beside 0.04
  ng/mL is "< 0.04", and 0.04 High). And a PDF report's flag that says neither way ("A", "Abnormal") on a value inside
  its range was kept with none, so Labs, the heatmap, the summary and share links showed nothing and, since the drawer
  shows Labs' flag, it did too; it's now kept and shown as ◆ Flagged (Abnormal in the summary and share links),
  marked and counted on the heatmap and the Timeline, and the Overview no longer says it "In range".
- **A result that came twice is one result everywhere, not only once linked** (#825): a Potassium 5.2 imported with
  its report's 3.5–5.1, then again from a portal at the same time with no range, was High in Labs' table and the
  summary, but the Overview's tile read the later copy alone (no ▲ High, "no change" from its own copy) and its list
  of what's outside its range left it out, and Labs' chart drew the copy's dot over the ▲. Now copies of a result at
  one time (the same lab, unit, value and value as given, from two imports or twice from one) each have any range and
  flag either has, as the summary and share links give them (#781), and the page shows the result once: the
  Overview's tile and list, Labs' chart (one mark, a ▲ never drawn under a dot) and table ("also from 1 more
  source"), the heatmap (one cell) and the lab panel, and each import's lab day flags it in the drawer and counts it
  on the Timeline. Same result still links them, to show the drawer's rows once too.
- **Two results marked "Not the same" stay two** (#833): two results of one lab, unit, time and value were read as
  one on every page (#825) and in the summary and share links (#781) even after the person said they aren't the same
  result, so one was hidden, its range and flag given to the other, and the counts dropped. Now each keeps its own
  range and flag everywhere: Labs' charts and tables, the heatmap, each import's lab day in the drawer and on the
  Timeline, the summary and share links. At one time the flagged one is drawn over the other and read as the latest
  (the Overview's tile, its list and a sparkline's dot, a trend's Now), and the Overview's change is from the result
  before that time, never from the other.
- **The drawer names a range that came from a result's other copy** (#834): since #825 a copy whose own report printed
  no range is judged against its other copy's, but its row in the drawer showed ▲ High beside an empty Ref range. The
  cell now says that range and where it came from, "3.5–5.1 (from the other copy's report)", as a range from Settings
  is named "(settings range …)".
- **A report's flag that says neither way is "Flagged", and counted as flagged, not "outside the range"** (#819): a
  report's "A" (◆) on a value inside its range was counted and headed as outside it, in the Overview's "Outside its
  reference range at its latest result", Labs' chart header ("7 outside reference range" on results inside it), a
  share link's chart and the visit summary's notes, which named only High and Low; and it was "◆ Flagged" in the app
  but "◆ Abnormal" in the summary and share links. Now every heading, count and note of flagged results says them by
  one rule, adding "or flagged on its report" where a ◆ is among them (the Overview's list, Labs' chart headers and
  words, the Legend's ◆ key, the heatmap's column, the lab panel, the Timeline's badges and line, the drawer, a share
  link's chart, and the summary's heading, charts and notes and its PDF), and ◆ is "Flagged" everywhere.
- **Type them in says a range as Labs does** (#826): the line under a typed result said "range under 5" for both "<5"
  and "<=5" (and "over 60" for ">60" and ">=60"), so a CRP of 5 read "range under 5 · ▲ High" with one and "range
  under 5" unflagged with the other, while Labs then said "< 5" and "≤ 5". The server now sends whether the range
  leaves its limit out, and the line says it as Labs will: "range < 5 · ▲ High", "range ≤ 5", "range ≥ 60",
  "range 3.5–5.1", a flag that says neither way "◆ Flagged".
- **A report's "A" flag is kept from every importer, and comes back from a FHIR export** (#817): a flag that says
  neither way ("A", "AA", "Abnormal", "Critical") in a spreadsheet's Flag column, a FHIR resource's interpretation, or
  a C-CDA's or CareSpace's interpretation code was placed by the range alone, so on a value inside its range (or with
  none printed) it was dropped and every view said it in range (the C-CDA importer kept it on the drawer's row only),
  and the FHIR export's interpretation "A" was lost when it was read back in. Now every importer reads a printed flag
  by one rule, as the PDF importer did: H or L as printed, a flag that says neither way placed by the range where it
  can be, else kept and shown as ◆ Flagged, "Flagged" in the summary and share links too (#819). A result that came
  twice, its "A" in one copy with no range printed and its report's range in the other, is placed by that range
  whichever was imported first (#825; it was ◆ Flagged on a value past it where the "A" came first).
- **A C-CDA's range given as text alone is read, its edge kept** (#827): a reference range with no low and high of
  its own, only its text ("<5", "<=5", ">60"), was read only where it said "a - b", so the rest were dropped: Labs, the
  Overview, the summary and share links showed no range and no flag while the drawer showed "<5" beside the value. It's
  now read by one parser of a range as text, which the FHIR importer uses too ("≤ 5", "less than 5", "up to 5" and a
  unit after it as well), keeping whether its limit is in it: 5 is High against "<5", in range against "<=5".
- **A report's printed flag is kept on the way out and when pasted** (#835): the FHIR export wrote an interpretation
  only for H, L, HH, LL and A, so a PDF report's "Abnormal", "AA", "Critical", "Alert", "High" or "Low" went out with
  none, and an in-range "Abnormal" was lost when read back; Type them in's paste kept only High and Low, so a pasted
  "A" or "Abnormal" was saved with no flag though a spreadsheet upload of the same rows kept it; and a spreadsheet's
  "Abnormal" or "Out of range" column saying "Y" or "Yes" wasn't read. Each now goes through the one rule: the export
  writes each printed flag's code ("A", "AA", "H", "HH"...), which reads back as the same flag; a pasted flag is kept as
  printed and read as an upload's is, each row saying what it became; a yes in such a column is a flag, a no isn't.
- **CareSpace and MyChart read a range given only as text, its edge kept** (#836): the gap #827 closed for C-CDA. A
  result whose range came only as its displayed text ("<5", no low or high) was kept with none, so Labs showed no range
  and no flag while the drawer showed "<5" beside the value. Both now read it by the one parser of a range as text: 5
  is High against "<5", in range against "<=5".
- **A flag stored as its report printed it reads the same on every page and in the summary** (#839): a flag kept as
  printed by an older import ("N", ">", "<", "Normal") read ◆ Flagged on Labs, the Overview, the heatmap and the drawer,
  while the summary and share links read "N" and "Normal" as no flag and ">" as High, so a normal result could read
  "◆ Flagged" in the app. Every page and the server now read a stored flag by the one rule an import reads a printed
  one with (#817): ">" and "HH" High, "<" and "LL" Low, "AA" placed by the range where it can be, "N" and "Normal" no
  flag, so the range says it (a range from Settings where the report printed none). Nothing stored is changed and
  nothing needs importing again; a result's copies are put together with their flags read so.
- **A result already here is never skipped with the range or flag an upload brings for it** (#846): a spreadsheet of
  results with no range, then a C-CDA of the same results with its report's 135–145 and High: the C-CDA's copies were
  counted as duplicates and left out with their range and flag, so Labs, the Overview, the summary and share links
  said 150 unflagged while the C-CDA's lab day said "Out of range 3"; the other way round, the spreadsheet's lab day
  said "Out of range: None". Now an upload's copy of a result already here is skipped only where it says nothing of
  its range and flag that a copy there doesn't and its lab day's row is skipped too; otherwise it's added and read as
  one result with the other (#825), and the review says so: "4 lab results already here are added again from this
  file with its report's range and flag, so neither report's is lost."
- **Two copies of a result whose reports print different ranges stay two results** (#847): a spreadsheet's CRP 5 "<5"
  and eGFR 60 ">=60", and a C-CDA's of the same results "<=5" and ">60", were read as one result each (#825), the
  first's range and flag given to the other, so the C-CDA's lab day said "5 mg/L <=5 ▲ High" and its eGFR, Low by its
  own report, showed nowhere until the pair was marked "Not the same". Copies are now one result only where their own
  ranges agree or one has none; where both print a range and they differ (in the edge or the limits), each keeps its
  own range and flag on every page, in the drawer, the summary and share links, the flagged one read as the latest.
- **"=>60" is a low, and every importer reads a range as text one way** (#850): a spreadsheet and Type them in read
  "=>60" as a high of 60, so an eGFR of 90 beside it was stored "≤ 60" and High, and read "< OR = 5", "> OR = 60",
  "less than or equal to 5" and "greater than or equal to 60" not at all (no range, no flag, the check line saying it
  couldn't be read); the C-CDA, FHIR, CareSpace and MyChart importers read no decimal comma ("5,0 - 10,0"), a PDF
  report's range no words, and the FHIR export sent "≤ 5" and "< OR = 5" as text alone. Spreadsheets, Type them in,
  PDF reports, the FHIR export and every other importer now read a range by the one parser of a range as text, which
  takes a decimal comma where it can't be a thousands separator, and a spreadsheet's own decimal commas: each spelling
  gives the same range, its edge and its flag from every one. Results imported before keep what they were read as;
  importing the file again reads them anew.
- **No view reads a flag's letter itself: Labs' list, Settings' preview of the tiles, the lab panel's counts** (#845):
  places that read a result's flag by its letter got a report's "A" (#817) wrong. Labs' list of labs marked anything
  but "H" with ▼, so a Sodium 140 flagged "A" inside its 135–145 showed "▼ 140" in red, read as Low. Settings' preview
  of the Overview's key-lab tiles read the flags of a lab's first series as sent, H and L only: no ◆, no ▲ or ▼ worked
  out against a range (its report's or one from Settings), an older import's "HH" or "N" not read as #839 reads them,
  and a lab's latest from another import missed. And the lab panel counted a ◆ inside its range as not inside it, and
  a flagged result with no range as one with a range ("0 of 2" inside, of two with none). Every view now reads a flag
  through one place, its mark, word and way (ranges.js), and a check keeps any other from reading its letter: the list
  marks a ◆ as ◆, Settings' preview shows what the Overview's tiles do, ◆, a range from Settings and all, and the panel
  counts a ◆ with a range as inside it and a result with no range as having none.
- **Two results at one time: the keyboard steps past them, and both are said** (#848): on Labs' chart and the lab
  panel's strip, → stopped at two results of one time (two imports' draws, or a pair marked "Not the same") for good,
  and the readout, tooltip and announcement gave the first of them, so the ▲ High one, drawn over it, was never said
  (only the table listed it); Compare said one result a lab. The keyboard now stops at that time once and goes on, and
  every chart says each result there, told apart by its flag and range: "2 results: 5.6 mmol/L ▲ High (3.5–5.3);
  5.0 mmol/L (3.5–5.1)".
- **#819's longer words fit at 200% text on a phone: the Timeline's badge, the heatmap's counts** (#849): with text
  at 200% on a phone (320 to 412 px), a lab day's badge on the Timeline, kept on one line ("▲ 6 out of range or
  flagged"), ran past the screen's edge, and the heatmap's counts heading, "Outside or flagged", made the grid wider
  than its box, which cut off each row's count (at 360 px none showed). The badge's words now wrap, each whole, and the
  heading takes as many lines as its room needs, the rows lower to make room for it.
- **Removing a reminder's time is said, and Enter in a time doesn't save the reminder** (#853): Remove time 2 said
  nothing, and focus went to the field that now has its name, so a screen reader heard "Time 2" again; since #830 that
  field had focus, and a second Enter there saved the reminder a time short and took the drawer back to the
  medication. Removing a time now says "Time 2 removed; 2 times left", and Enter in a time does nothing: Save saves.
- **"0,500" is never read as 500** (#859): in a comma-delimited spreadsheet that writes decimal points, and in Type
  them in, a value or range "0,500" was read as 500 (its leading 0 taken as a group of thousands), a thousand times
  the value. No thousands follow a leading 0: a spreadsheet with "0,500" among its values writes decimal commas, so it
  is 0.5 there (and "1,250" 1.25), as with semicolons and where a file doesn't say (a C-CDA, FHIR, CareSpace, MyChart
  or PDF report's range); where the file's commas group thousands it isn't read, but kept as printed, a text value or
  a range not used for the flag, which the upload's warnings and Type them in's notes say. A number grouped in a way
  thousands can't be ("12,34.5", "1234,500" in such a file) isn't read either.
- **A chart's readout keeps its height, so the chart never moves under the pointer** (#865): Labs' chart said #848's
  two results at one time in its header in a line too long for it, which wrapped the header: the plot dropped 28 to
  37 px (68 at 150% text) from under the mouse, which then hovered nothing, so the readout said "Latest" again and the
  plot jumped back, and the ▲ High there couldn't be hovered; at 900 px one result's readout did the same. Compare's
  readout under a lab's pick grew a line the same way (#863), and on a phone Labs' readout was cut to one line with
  "…" (#862). Each readout is now laid out for the longest it can say (its lab's latest or any of its times, in any
  period), so it's the same size whatever it says, and on a phone it wraps to its words, uncut. Where the header's
  line has no room for the longest, what doesn't fit is on the next line from the start, at its end.
- **Labs' list names a lab's latest flag by its word** (#866): each lab's checkbox is named with its latest result,
  and that result's mark was in the name as a symbol, so a screen reader said "black diamond 20 U/L" for ALT's ◆, and
  read ▲ and ▼ as symbols too. The name now says "20 U/L, Flagged" ("High", "Low"), the mark hidden from it and shown
  as before.
- **Labs' list names each lab's checkbox by the lab and its latest alone** (#872): the "What is this test?" link sat
  inside the checkbox's label, so a screen reader heard "Hemoglobin What is this test? Hemoglobin: “Hemoglobin Test”
  on MedlinePlus, opens in a new tab 14.4 g/dL". The checkbox is now "Hemoglobin, 14.4 g/dL", the link beside it
  with its own name.
- **A readout's room holds two results at one time as it says them, so the chart doesn't move at any width** (#894):
  #865 laid each readout out for the longest it can say, but held two results at one time in the file's order while it
  says the flagged one first; wrapped, what it said could take a line more, and the chart still dropped from under the
  pointer at some widths (Compare 18 to 36 px at 520, 712, 792, 920, 1060 and 1352 px among others, with text as usual
  to 200%; Labs 20 to 41 px at 320 to 332 px). The room is now built by the same words, in the same order, as what's
  shown, and no chart moves at any width from 320 to 1400 px.
- **A readout's room holds whatever it says at the width it's shown, so with two results at one time the chart never
  moves** (#900): the room held the widest three things a readout can say, as one line, but wrapped, a narrower one
  could take a line more; on profiles with many times of two results the chart still dropped 18 to 41 px at some
  sizes (Compare at 803 to 818 px with text as usual and 461 to 467 px at 200%, Labs at 362 to 378 px at 200%, and a
  finger on a phone moved Labs' plot as much). Each readout is now as tall as the most lines anything it can say takes
  at the width it has, every word measured by the page as it's drawn, and set again as the window's resized, a font
  loads or the text's size changes, so no chart moves at any width from 320 to 1400 px, 1 px apart, with text from
  100% to 200%. Nothing more is laid out at a hover.
- **At rest a chart's readout says both of two results at the latest time** (#904): with two results at the period's
  latest time, Labs' "Latest" and Compare's named one of them, and so did each chart's name for screen readers. Both
  now say both, as hovering that time does: "Latest: 2 results: 5.6 mmol/L ▲ High (3.5–5.3); 5.0 mmol/L (3.5–5.1)".
- **A lab's panel says both of two results at one time too** (#974): its Latest named one of two results at the
  period's latest time, and its First one of two at the first. Each now says both, as the charts do: "2 results:
  5.6 mmol/L ▲ High (3.5–5.3); 5.0 mmol/L (3.5–5.1) · Oct 26, 2026".
- **A lab's panel's change from first to latest with two results at one time** (#982): with two results at the
  period's first or latest time, "First to latest" took whichever came last in the file ("+1.5 mmol/L", 4.1 to 5.6,
  with 5.0 at that time unsaid), and with every result at one time it gave a change between them. It now says the
  change to or from each ("+1.5 mmol/L (+37%) to 5.6 mmol/L; +0.9 mmol/L (+22%) to 5.0 mmol/L"), on a row of its own,
  and "Both at one time" where there's no first and latest.
- **The browser check hears each keyboard step of every kind of chart** (#913, `tests/browser_check.py`): a review
  read the page's live regions empty once after a chart's arrow key, which nothing checked. Every kind of chart (Labs'
  charts and event track, a lab's panel's strip, Compare and its before and after, Costs' two, Body and activity's
  charts, the glucose profile, the growth charts and an ECG) is now stepped by keyboard and what's said read after each
  step: each says what's shown there. They all did; the check fails if one says nothing.
- **A result already here typed or uploaded again is kept only with its own row, and said for what it brings** (#868):
  Potassium 5.3 typed in with no range, then again with "3.5-5.1": its check line said "already in this profile: it
  won't be saved again" and the save "Saved nothing new" with no Undo, yet its result was saved, with no row of its
  own, so both lab days of that date counted it ("4 out of range or flagged" beside a drawer of 3). Now Type them in,
  an upload and a sync follow one rule: a result already here is left out, or kept with its own row and lab day and
  said for what it brings ("already in this profile: added again with its range, so neither is lost"), counted in the
  save with its Undo; one the upload gives no row of its own is left out. An upload's review says the same of each copy,
  "with its report's range", "with its report's flag", or "to go with its own lab day" for a file that prints neither
  (it said "with its report's range and flag" of every copy).
- **A result its source sends again amended is updated in place, never copied** (#869): a connected source's
  Hemoglobin 12.1 (13.5–17.5, Low) corrected at the source to 12.0–15.5 and Normal came back at the next sync as a
  second result beside the first, Labs saying "2 results · 1 outside reference range", and its lab day's row, updated
  in place, read the old result's Low beside the new range; the same FHIR file uploaded again with a range corrected
  did the same, and a flag changed with no range was lost. Now the same record from the same source (its row in the
  report or the day it came in, by its key) is updated in place, its range, flag and row as the source gives them now,
  in every view; an upload's review says so ("4 lab results already here from the same source are updated with the
  range and flag this file gives now"), its button "Update 4 lab results" and its hint "Nothing is saved until you
  update the results", and undoing the sync or the upload puts back what was there.
- **A number printed with a comma, as a bound or in scientific notation reads back from the FHIR export as it was
  imported** (#870): the FHIR export read each result's value as printed with a reader of its own, the number it was
  imported as only where none was printed, so "4,5", "12,5" and "0,500" from a spreadsheet with semicolons, "1,250"
  from a comma-delimited one, and "=<5" and "≥60" went out as text beside a range and a flag; read back (the FHIR
  importer kept any value with a comparator as text too), they had no number, range or flag, and the Overview's
  out-of-range list lost them. A PDF report read "0,500" as 500 (a Troponin I ▲ High) and "0,05", "4,5" and "=<5" not
  at all (their rows left out); the C-CDA and CareSpace importers read no decimal comma in a value, nor "=<" or "≥";
  and no range in scientific notation was read ("<1.0E4" was a high of 1). Every importer and the export now read a
  number by one reader, with what each source says of its decimal mark: the export writes the number each result was
  imported as, with its comparator for a bound, and a limit that leaves its edge out from its number where the text
  as printed would read otherwise ("<1250" for a spreadsheet's "<1,250"); the FHIR importer reads a bound as one; a PDF
  report reads its values and ranges with the decimal mark its lab writes, so Quest's and Labcorp's, US labs', read
  "1,250" as 1250 and leave "0,500" unread, kept as printed and said in the upload's warnings, as a comma-delimited
  spreadsheet's are; Quest's "> OR = 60" printed as a value is read as a bound (its row was left out), on the page as
  on the server; and "5.0E3-1.0E4" and "1.2E-3" are read everywhere. Results imported before keep what they were read
  as; undoing their import and importing the file again reads them anew.
- **A file imported again after its reading changed adds nothing, and a copy printed "4,5" or "=<5" is matched**
  (#874): #870 reads a FHIR bound ("<=5", ">60") and a C-CDA's "4,5" or "=<5" as numbers where they were kept as text,
  and the FHIR export writes "=<5" and "1,250" as numbers where it wrote text, so a file imported before, uploaded
  again, added each result again: charted beside the same result listed as text. The import's preview matched a result
  only with one of its kind, a number with a number and text with text; now a result already here as text is the one
  a number reads as (its number and comparator, by the one reader of a number, whichever decimal mark the file
  writes), and the other way round, so the same file adds nothing. "Possibly the same result" from another source read
  "4,5", "=<5", "≤ 5" and "1.2E-3" as no number, so such a copy was never offered as one; it reads each value as the
  importers do. And the review's few new results show "=<5" and "1.2E-3" as printed (it said "5" and "0.0012"). On
  the page, a value is read the same way, by one reader: in another unit (Settings' SI units) Labs said "=<5" and
  "> OR = 60" as a plain number, their bound gone ("0.500"), and the drawer's row of "> OR = 60" kept its 60 beside the
  other unit, its "=<5" left in its own.
- **Type them in says a value typed as a bound as one** (#875): "=<5" typed in was saved as a bound, at most 5, and
  flagged so, but its row's check line said "5 U/L", an exact value. It now says "≤ 5 U/L" ("< 0.5", "≥ 60", "> 10"),
  as Labs words a limit, by the comparator the server read.
- **Another source's copy of a result never takes the place of the one here** (#885): #869 took a FHIR result in no
  report for the same record as any other source's at that time, as both sit under a key naming only their day. A
  hospital's Potassium 5.3 (3.5–5.1, High), then a health plan's file of it with no range: its review said "1 lab
  result already here from the same source is updated", and Labs and the lab day then said 5.3 with no range and no
  flag; with a range of its own, the plan's replaced the hospital's. A sync did the same, and also replaced an
  upload's lab day of that day with its own rows. Now only the same record from the same source is updated in place,
  found by its own id (an Observation's, a report's): another source's copy is kept as a copy, with its own range and
  row, or left out as a duplicate, and the hospital's result keeps its range and flag.
- **The drawer never converts a value its import kept as text** (#886): with SI units chosen, a Creatinine "0,500"
  that its import kept as text, as a comma-delimited spreadsheet that groups thousands, a Quest or Labcorp PDF and Type
  them in do, said "44.2 µmol/L · Reported 0,500 mg/dL" in its lab day, unflagged, since #874 read each row anew with
  no decimal mark known; a range left unread ("<0,500") was converted the same way. Now a row is shown in another
  unit only as its import read it: its value as its result's number, as Labs says it, its range by the limits its
  import read ("<1,250" there is now converted as 1250); a value kept as text, or a range left unread, stays as
  printed.
- **Ticking one result to add again adds only that result** (#887): a C-CDA uploaded again with only ALT ticked under
  "Already here", the button said "Add 1 lab result", but the save added all four results of its report, "4 lab
  results in 4 tests", and a second lab day "4 lab results" for the same draw. Now only what's ticked is added, with
  its own row in a lab day holding only it ("1 lab result"); ticking the lab day adds each of its results, as before.
- **A sync updates its own result and its row wherever they are, in the draw's one lab day** (#899, #897): where the
  day's lab results came from another import (the portal's own export uploaded before connecting, or the portal
  connected again after a Disconnect that kept its records), LDL corrected at the source ("<130" and High, then "<200"
  and Normal) was updated in Labs but its row still read "<130 mg/dL", now unflagged, and the pull added a second lab
  day for the draw ("2 lab draws"); after another source's file of that day, a result the pull left out as a duplicate
  kept its row there, read against the other's result. Now each row is found by its own record (its Observation)
  wherever it is and updated there, with its result; a result new that day has its row beside it and joins the day's
  lab day, a duplicate's row is left out with it, and undoing the pull puts back both result and row. Lab results a
  connected source saved before #885 take their rows' records from what the source has sent, once, at the first start
  (schema version 40); an upload's can't, as nothing left names them.
- **A lab day counts the results whose rows it holds, wherever they came from** (#905): since #899 a pull's new result
  joins the day's lab day an upload made, and with no lab day of its own import it was counted in every lab day of its
  date: a C-CDA's lab day of the same date said "1 out of range" on the Timeline, with no such row in its drawer. Now a
  result is the lab day's that lists the lab event holding its row, whichever import made either; its search words,
  its badge and its ▲ under a search follow, as its drawer does. A result with no row anywhere counts as before.
- **Undoing in any order leaves a lab day listing what's there** (#908): with an upload's lab day joined by two pulls
  (#899), undoing the upload, then the later pull, wrote the lab day back as the first pull had left it, still listing
  the upload's results, gone: "5 lab results" on the Timeline over the one ALT row in its drawer. The same with the
  connection's own first pull in the upload's place. Now a lab day put back lists only what's still there, titled for
  it ("1 lab result"), and goes once nothing of it is left, whichever order the three are undone in.
- **A weight typed in on a day the phone's scale has one is the one shown, and the save says so** (#822): typed in
  under Type them in, it was saved but drawn, tabled and sent nowhere, as the phone's file won the day, and the check
  line said nothing. Now a weight or a step count typed in is its day's, over the phone's or an Apple Health export's,
  whichever came first: its check line says "replaces the smart scale's 176.8 lb for that day (undoing this save brings
  it back)" (or the one typed in before), and Body and activity, the Overview, the visit summary and share links show
  it as typed in. Undoing the save brings the scale's back.
- **A CareSpace export's results for tests Sanguity doesn't know chart like any other importer's** (#851): "C-Reactive
  Protein" and "eGFR" from a CareSpace / OncoEMR export were kept in their lab day's drawer alone, with no series on
  Labs and no word at the upload, as was a result given as words ("Yellow"). Each is now a lab of its own name, with its
  range, flag and source, offered at the review for matching to a lab you have, as the FHIR, C-CDA and spreadsheet
  importers do; a value that isn't a number is that lab's text result.
- **Export as FHIR writes each of a C-CDA organizer's results once** (#876): where a panel's results had times of their
  own (08:30, 08:45, 09:10), the export looked for a report's results only at its lab event's time, so each later one
  went out twice, as the report's row at the panel's time, without its range, and as the result at its own time, and
  came back as two. Each result now goes out once, in its report, at its own time.
- **A lab's panel says a change to its results' own decimals, a decimal comma's too** (#888): results printed "4,5"
  and "4,9" read as having no decimals, so "First to latest" said "+0 mmol/L (+9%)" and the median of "4,5" and "4,6"
  "4.5"; "1.2E-3" read as having one. Each result's decimals are now read by the page's one reader of a value, so
  they're "+0.4 mmol/L (+9%)" and "4.55".
- **A converted value keeps its figures, however small** (#898): shown in another unit, a value was written to as many
  significant figures as it was reported with, but to 6 decimal places at most, so a very small one lost them: a
  Creatinine "1.2E-3 µmol/L" was "0.000014 mg/dL", about 3% off. It's now "0.0000136 mg/dL".
- **An uploaded Apple Health export keeps no cycle records once tracking is off, and never sexual activity** (#555):
  the export.xml itself was kept as it came, its cycle records, basal body temperature and sexual activity in it, until
  its review was cancelled or its import undone, whatever was deleted, as the cycle card said. Now it's written again
  without them, streamed and otherwise byte for byte as it was, when cycle tracking is turned off or its data deleted,
  and as it's uploaded: sexual activity always, cycle records and basal body temperature while tracking is off, as the
  watch receiver keeps a phone's uploads. The card's "What deleting reaches" says so. One an older version kept as it
  came, or a backup made by one brings back, is written so once, at the first start after updating.
- **A lab day lists the tests it holds, not the ones it was imported with** (#889): a lab day kept with fewer results
  than its file had (some already here) was titled for what it held but kept its file's list of tests: Potassium typed
  in, then again with Glucose and Sodium, read "2 lab results · Glucose, Potassium, Sodium" on the Timeline; after a
  pull or an Undo, "1 lab result" sat under "CBC with differential, Lab results" for one ALT. Now wherever a lab day's
  list changes (duplicates left out of an import, a pull joining it, an Undo, an entry hidden, a result linked as the
  same as another source's), one rule titles it for its results, lists their tests and counts their flags.
- **No lab result is saved without its row** (#878): a result new to the profile was saved with no row and no lab day
  where the report or day it came in was already here: a report sent again with a result added, another source's
  FHIR file of a day already here (a health plan's after a hospital's, a portal's export after a hospital's file, a
  portal connected after its export was uploaded), a CareSpace panel, an Epic order or a C-CDA organizer sent again.
  The Timeline's badge counted it in every lab day of its date while no drawer listed it, and a correction pulled
  later added a second result beside it. Now each new result, a text result too, is kept with its own row, in a lab
  day holding it.
- **A text result ticked to add again comes with its row** (#901): a urine colour ticked under "Already here" in a
  file uploaded again was saved with no row and no lab day. Now it's added with its own row, in a lab day holding only
  it, as a number ticked is (#887).
- **A FHIR result is the same record whichever file it comes in** (#879): an Observation uploaded on its own after
  coming inside a report (or the other way round) was taken for another source's result: kept as a second copy with
  a lab day of its own beside the report's, or, with its range corrected, added as a second result. Now it's found by
  its own id: the same again adds nothing, and corrected it's updated in place, its row with it, with an Undo.
- **A vital sign keeps the range and flag another source gives it** (#880): a hospital's heart rate with no range, then
  a portal's FHIR file of the same reading with its range and High, left the portal's copy out (since #868 a copy is
  kept only with its own row, and a visit's vitals have none), so the reading showed neither. Now the copy is kept,
  and the reading is shown once with the range and flag.
- **Merging two lab days by hand keeps both days' results** (#915): results typed in for a day, merged into the
  portal's lab day of that date, disappeared from its drawer while its Timeline badge still counted their flags. Now
  the merged lab day lists both days' results, titled for all of them, and its badge and drawer agree.
- **A result the portal adds to a report has its row beside it** (#881): a GGT the portal added to the CBC report it
  had sent before went in the report's lab event where it was, the uploaded export's or the first pull's, so its row
  sat in another import than its result: the drawer found no result for the row, and Labs' GGT had no row in any lab
  day. Now a report's rows are placed one by one, each by its own record, as a day's are (#899): a result new to the
  report has its row beside it, in a lab event of the pull's own of that report, in the draw's lab day, and Undo and
  Remove take a result and its row together. A row saved apart from its result before (a pull's new result whose row
  went in the first pull's lab event, before #899) is moved beside it the next time a pull reads that day.
- **A result saved before #885 that its source corrects is updated, not added again** (#909): the portal's export
  uploaded, then the portal connected, or the portal connected again after a Disconnect that kept its records, all
  before #885: LDL corrected at the source added a second result (162 against <200 beside 162 against <130, High), as
  nothing named the lab events' rows' records and the start-up's pass (#899) can't reach them. Now a pull gives the lab
  events of the days it reads their rows' records from what the portal has sent, a connection's to the same portal and
  an upload of its export where every row is the portal's, and the corrected LDL is updated in place, result and row.
  Another source's results of that day keep none.
- **A pull joins its own source's lab day of the draw** (#912): with a hospital's lab results of a day and the
  portal's export of the same day uploaded, each its own lab day, a pull's new result that day joined the earliest
  lab day of its date, the hospital's, so the portal's draw was split across two lab days. Now it joins the lab day of
  its own source's draw, the one listing the portal's records, and the hospital's stays as it was.
- **Each lab result is listed by one lab day, from the first pull on** (#910): part of the portal's export uploaded (a
  CBC report), then the portal connected: its first pull's new results made a lab day of their own beside the
  upload's, two for one draw, and a later pull then listed the upload's CBC in the connection's as well, its results
  in both drawers and the badge ("2 out of range") apart from the drawer's 3. Now a first pull's results join the lab
  day of their source's draw as a later pull's do, each lab event is listed by one lab day, and a lab day no longer
  lists an upload's results once that upload is undone.
- **Undoing a pull puts back what it changed, whatever a later pull changed beside it** (#911): a pull changed the
  CBC's Hemoglobin (Low, then Normal), a later one the same report's Platelet Count; undoing the first kept the later
  pull's version of the whole report, so the Hemoglobin stayed Normal while Import history said it "gets back the
  range and flag it had". Now a later change keeps its version only for the result it changed itself: the Hemoglobin
  is Low again, result and row, and the Platelet Count as the later pull left it.
- **Remove, Put back and Undo in any order leave every lab result in its lab day** (#914): removing what a connected
  source brought left its lab events listed by the upload's lab day so Put back could bring them back, and undoing a
  pull meanwhile dropped them from it for good; removing the connection's own lab day took the pulls' records of what
  it was with it, so after Put back undoing a pull left it saying "6 lab results" over 5; and undoing the upload
  meanwhile took its lab day with it, Put back bringing the ALT and the GGT back with none. Now the lab events taken
  out leave the lab days that stay and go back in them, or in one made again as it was, the records of what each was
  come back with them, and an Undo meanwhile is undone in what's kept, whatever the order.
- **A result its source amends in value is updated, not added beside the old one** (#877): LDL corrected at the source
  from 162 to 165 (the same Observation), pulled again or in a FHIR file uploaded again, was added as a second result
  with a row of its own, so the old value showed beside the corrected one in Labs and in the lab day. Now the same record
  from the same source is updated in place whatever changes, its value too, result and row where they are; undoing the
  pull or the upload puts the old value back. The review and the Undo say "the value, range and flag".
- **Export as FHIR holds the records as the app shows them** (#916): since #589 the bundle was made from the records
  as imported, as Export everything's data.json is, but with nowhere to carry the corrections: a hidden visit went out
  as an Encounter, a merged-in one as one of its own, a renamed one under its old title, a date fix, "Not a hospital
  stay" and a change of category were lost, and one result two sources gave, linked as the same result, went twice.
  Now every correction and same-result link is applied first. Sanguity's own zip still holds the records as imported,
  with the corrections beside them.
- **An uploaded export keeps only what its profile imports** (#918): an owner's Export everything uploaded on another
  profile's import page kept every file of its zip as the upload's, and an upload is in every editor's Export
  everything: the old profile's activity log (who opened it, from where), owners only there, was then downloadable by
  the new profile's editors, and its cycle records stayed whatever that profile's cycle tracking. Now the upload keeps
  neither its activity.json nor, unless cycle tracking is on there, its cycle/cycle.json (until it's turned off or the
  cycle data deleted); the command line's import doesn't keep the activity log either, and uploads an older version
  kept whole lose them at the next start.
- **A Health Link contacts only the servers its page named** (#919): Paste a Health Link said "Fetch and preview
  contacts <its host> once", but a file its manifest kept on another server, and a Health Card's issuer (for its
  public keys), were fetched as well, each learning this server's address and when the link was read. Now the page
  says beforehand that it asks about any other server, and the fetch stops before contacting one: the page names
  each and what for, and Contact them too and fetch fetches the link again with them confirmed.
- **Changing your password, or removing a passkey, turns off your calendar feeds** (#597, the owner's decision): since
  #590 signing out everywhere, an admin's reset and a recovery-code sign-in end the account's calendar feeds, but a
  password change and a passkey's removal signed every other device out and kept them, so an address someone else
  copied, or a lost phone's calendar app, kept getting updates. Both end them now. Change password says beforehand how
  many it will turn off, and so does Remove passkey's question; each says after that they went and where to make new
  ones (Sharing, Calendar feed). Turning off your own authenticator app keeps them, as before.
- **Change password's word about your calendar feeds is read with it, and counts them as you get there** (#962): the
  line saying how many feeds a password change turns off wasn't tied to the form, so a screen reader reaching Change
  password heard nothing of it, and it counted the feeds as the page loaded, so one made or turned off since, in
  another tab, went unsaid or was still said. It's now the form's and its button's description, counted again as you
  come into the form; Remove passkey's question counts them as it asks too.
- **Two moods for one day saved at once save one** (#925): the journal checked that a day had no mood yet before
  taking the write, so two saved at the same moment (a double tap, or two people) both saved, and then neither could
  be changed ("There's a mood entry for that day already"). Now the check is made inside the write, the second is
  refused, and a mood changed on its own day is fine, so two left from before can each be changed or deleted.
- **A claim merged into its twin counts once** (#924): a claim typed in from the paper EOB, then merged into the
  insurer's same claim in its drawer, left both Costs rows under the insurer's, so its share was counted twice in
  "Your share" and out of pocket. Now the insurer's row is kept, the merged-in one filling in only what it lacks, as
  the drawer does; undoing the merge gives both back.
- **Hiding one lab event hides only it** (#937): a lab event shares its day's key with every other import's lab event
  of that day (the uploaded export's, each pull's, another source's file), and a lab day with every lab day of its
  date, so hiding the ALT a pull added hid the whole day's results from the lab day's drawer, and hiding a hospital's
  lab day hid the portal's too; the same went for renaming one or fixing its date. Now an edit of a lab event or a lab
  day finds only the one holding what it held, and hiding it again replaces only its own edit.
- **Putting back what a connected source brought never doubles what's back since** (#922): medications removed from
  a connection, turned on again and pulled, then the removal undone from Import history, left the same prescription
  twice; the problem list kept a condition twice, and lab results an LDL twice in two lab days of one draw. Now Put
  back leaves out what's here again, as the source sends it now, and brings back the rest (a condition no pull sent
  again, the draw's other results, in its one lab day). And the server refuses to remove a kind that's still
  pulled, as the page only offers it once the kind is off.
- **A list saved from a page loaded earlier no longer wipes out changes made since** (#923): the symptom groups were
  saved as a whole list from the page's own copy, so with one page adding "Asthma flare" and another, loaded before,
  deleting "Migraine day", the server was left with neither. Now a list (or any value saved whole: the Settings page's
  key labs, tabs or milestones, Labs' saved views, the visit summary's measures ticked, the Admin page's attachment
  kinds) is saved with the one it was made from, and refused if it changed since: the page reads it again, shows it
  as it is now and says so, and the change is made again on that.
- **A quick second tick of a list saves, even on a slow connection** (#956): since #923 a list saved whole is refused if
  it changed elsewhere since the page read it, but a second tick made before the first was answered (the visit
  summary's measures, the Admin page's kinds of attachment, on a connection taking 0.4 s an answer) was refused as
  changed "in another tab or by someone else", its box unticked again. Now one helper saves every such list, one save
  of it at a time, each going on from the page's own save before it.
- **A Settings save refused as changed in another tab keeps your other changes, and says so where focus is** (#957):
  the section was read again whole, so the person's other changes in it were lost, focus fell to the page and the
  refusal sat at the foot of a long card, out of sight. Now only the refused setting is read again, as it is now, the
  others stay as changed in the bar, and focus goes to the section's heading with the refusal under it.
- **A medication renamed takes its reminders, doses and side effects with it** (#921, #954): renamed in its drawer
  ("Lisinopril 10 mg tablet" to "Zestril 10 mg tablet"), a medication was grouped under its new name, but its
  reminders left the calendar feed and were listed under no medication, its doses stayed behind under the old name,
  and with pharmacy fills the old name lived on as a medication of fills alone holding the reminders while Today
  dropped the slot. Now a rename still groups a medication as it's shown (it joins a medication of its new name, or
  leaves one it shared a name with), and its reminders, doses and the side effects linked to it go with it in the same
  save, to the medication its newest listing is in now; undoing the rename puts them back.
- **A record uploaded again with something changed at its source is updated, whatever its kind** (#920): a portal's
  next FHIR export, after the doctor stopped a medication and resolved a problem, was left out as "already here", so the
  medication stayed current (its reminders and Today's dose buttons carried on) and the problem Active; an insurer's
  next claims spreadsheet left a claim Pending at $0 on Costs after it was processed. Now a record from the same source
  with the same id that says something else is updated in place, as lab results are (#869, #877): the review says so
  by kind ("1 medication and 1 problem or diagnosis already here from the same source are updated…", "Update 2
  records"), and undoing the import puts back what each said.
- **A record is updated only by its own source's newer file, and the review names each** (#955): #920 took any
  difference for a change, so another portal's export with the same plain FHIR ids replaced hospital A's medication
  and problem with clinic B's, November's export then March's put a stopped medication and a resolved problem back to
  Active, and a smaller export of the same portal wiped a visit's doctor, place and diagnosis. Now a record is updated
  only from the same server, never from an older version (its FHIR lastUpdated where given, else the date of the file
  it came in: a bundle's timestamp, else the latest date it holds), and never emptied of what a file leaves out. The
  review lists each record it would change and what changes ("status: Active → Stopped"), with a box to leave it as it
  is. Records uploaded before this change don't say their server, so a FHIR file uploaded again leaves them as they
  are (as before #920).
- **The Timeline's search says what its list says, and List workouts reads on while workouts are listed** (#444): a
  search only workouts matched ("walking") was said as "No events match.", while the list said 56 workouts were left
  out of it; now it's said as "Only workouts match: 56 workouts, left out of the list.", and a search that finds other
  events too adds the workouts not listed ("1 event matches" in the singular). With Watch the only kind shown, every
  workout is listed, yet List workouts read off and did nothing; it now reads on and can't be put off, its tip saying
  why. Body and activity's sync line moved out of the chart options with #442.
- **No Costs table scrolls sideways, and Show 200 more keeps focus** (#443): from 601 to 680 px the claims' eight
  columns didn't fit (Your share cut, dates on three lines), and at 375 px Prescriptions and every amount out of pocket
  still scrolled. Each table now follows the room its box has, so a phone held sideways or a docked drawer counts too:
  the claims are stacked rows under 680 px, and Prescriptions, the amounts out of pocket, HSA and FSA by year and the
  charts' tables under 560 px, each value named by its column. Show 200 more on the claims leaves focus on the first
  claim it adds. The Overview's Open Costs opens Claims, and Sources' "See them on Costs" after a payment opens What
  you paid, rather than the view last used.
- **A lab kept in two units shows each once** (#438): since labs were grouped by panel (#279), Hemoglobin in g/dL and
  in mmol/L, kept apart as two series, showed the mmol/L one twice and the g/dL one not at all in the Labs list, the
  heatmap and its table. The grouping keeps each series in its panel now, so each shows once with its own unit, the
  heatmap's grid naming the unit beside a name it shows twice.
- **A panel named one way everywhere, and Labs' charts in the list's order** (#441): a panel's name was in capitals on
  the Overview and the heatmap ("COMPREHENSIVE METABOLIC PANEL"), small capitals on Labs and in Settings, and Settings'
  preview of the key labs looked unlike the Overview. Now a name that came in capitals reads in sentence case, its
  abbreviations kept ("CBC with differential"), as a heading in the same style on the Overview and Settings' preview,
  and in the same words on Labs, the heatmap and its table. Settings' "Start from a condition" preview and Labs selected
  at first are grouped by panel too. Labs' chart view has headings (the list's, and its panels'), and its charts follow
  the list, under their panels' names, rather than the records' order. The heatmap cuts a long panel name short, whole
  in its tip, rather than run it into the grid; the Legend keeps 12 px from a phone's edge; and the key labs' change
  line keeps two lines' height under each panel again, so no row moves as the font arrives.
- **The records tabs read as one system: one heading scheme, the cost figures one way, every view in the address**
  (#442): the Overview and Body and activity had 18 px section headings over their cards while Medications, the
  Timeline and Costs titled their cards in 15.5 px, so "Today" was a section on one tab and a card on the next. Now
  every h2 on the six tabs is the same 18 px serif: a section's over its cards (whose titles are a step smaller), or a
  card's own on a tab of one card per question. The Overview showed Billed, Paid by insurance and Your share as tinted
  boxes, and Costs showed them the other way round as bordered tiles that looked like buttons; both now show **Your
  share, Paid by insurance, Billed by providers**, tinted in a card, as figures to read. Body and activity's charts
  have Labs' header: Show on charts, a **Legend** of the marks every chart shares (hospital stays, milestones) and an
  ⓘ, with the phone's last sync under it, out of the chart options' group a screen reader announced it in (#444).
  And Costs' Claims | What you paid is in the address (`#costs-paid`, kept on a reload), its switch named "Show the
  costs as"; picking a view on Labs, the Timeline or Costs adds a history entry as a tab does, so Back from the
  heatmap, the Journal or What you paid returns to the view before instead of leaving the tab.
- **Two units picked in a row and the page left at once keep both** (#453): lb then ft/in, then leaving before the
  server answered the first, still lost ft/in now and then (6 times in 80, in a loop). The save sent as the page was left (#419) went
  to the service worker first, which only passes the API on, and was lost when the page went before it had. The worker
  now routes the API straight to the network where the browser lets it (Chromium's static routes), so no API request
  waits for it.
- **Legends you can read: the hospital stay's swatch, forced colours, and Body's Legend kept open** (#450): the
  Hospital stay swatch on Labs, Body and activity and Costs' claims chart was its 7% shading alone, about 1.1:1 against
  the legend; it has the stay's edge now, 3:1 or more in light and dark. In forced colours the legends' swatches
  (Value, Reference range, Hospital stay, a Body card's lines, the heatmap's colours) were blank; they keep their
  colours, and the stay's edge is in the text's colour. Body and activity's Legend closed whenever the tab was drawn
  again (a resize, a dose logged) and left listeners on the window each time; its header is kept across redraws now,
  and a menu taken out of the page while open drops its listeners.
- **Lab names keep their abbreviations, and the Timeline, the Overview and Settings name and count labs as Labs does**
  (#451): a panel named in capitals lost its short abbreviations to sentence case ("Iron and tibc", "Sed rate (esr)",
  "Acth", "NT-probnp"); now a word of four letters or fewer, one with a digit and a hyphened one keep their capitals
  unless they're common words ("Iron and TIBC", "CBC w/ diff"). The Timeline's lab rows, their tips, the Overview's
  Recent and the drawer's results named panels in raw capitals; they use the same names as Labs. The Timeline's line
  said "45 lab draws, 100 results, 67 out of range", counting reports but values out of range; it counts the values,
  as Labs does ("442 results"). A key lab kept in two units showed the Overview tile of whichever came first, so its
  value could be stale; it shows the one with the latest result. Settings' Labs selected at first listed record names
  ("Automated Abs Neutrophil Cnt") where Key labs uses nicknames, and its ↑ and ↓ set an order nothing followed; it
  shows nicknames, with the record's name beside one, and Remove is each lab's one control.
- **Costs keeps focus, its rows work by keyboard, and its figures look alike** (#448): By month and By year, a type
  of care, a provider, a drug in Prescriptions and HSA only left focus on the page after Enter, and the
  out-of-pocket editor's Close did too; each keeps it now, Close giving it back to the row's date. What you paid's
  "What it was for" and "Who was paid" rows could be clicked but not reached by keyboard; they're buttons now that
  say whether they're picked. Its amounts scrolled inside a 420 px box (about three rows on a phone); they're in the
  page's own scroll, 200 at a time with Show more, and a row's editor opens under it rather than under the whole list.
  HSA and FSA by year came as an h2 before the view's own; the view's heading leads its figures now, with it an h3
  under it. The three claims figures sat two and one on Costs and unevenly on the Overview; on both they're three in a
  row where each has room, one under another where not.
- **Offline, nothing offers to save** (#449): #439 turned off today's dose buttons offline, but a medication's drawer
  still offered Log a dose, Add a reminder (a whole form) and a reminder's Edit, Turn off and Remove, and Costs'
  out-of-pocket editor its Paid with, Paid the claim and Save, each failing with "You're offline. This needs the
  server." Offline they're off now, a button saying "Needs the server: you're offline" as its tip and a field as its
  title, and a press or a form's submit does nothing.
- **An ⓘ stays open, with focus, when its tab is drawn again, and each is named and worded for its place** (#447): an
  ⓘ drawn by a tab got a new id each time, so on Medications, the Overview, What you paid and the Journal a window
  resized, a phone turned or a dose logged dropped focus to the page and closed the words it had open. Its id now
  comes from what it's about, so focus and an open ⓘ come back, and on a phone its sheet stays open as the phone turns,
  focus going back to the ⓘ once it closes. Settings' search finds the words behind a section's ⓘ ("Only exact
  conversions" shows Units, where it said nothing matched). The medications lane's ⓘ was named after the period
  ("About The last 2 years") and What you paid's after its heading ("About Out of pocket · the last 2 years"); they're
  "About the medications lane" and "About what you paid". The calendar feed's ⓘ sent reminders to "Timeline →
  Medications" and Today's ⓘ on the Medications tab sent you to that tab; they say "the Medications tab" and "below".
  Admin's provider directory says to run the download again now and then (Epic suggests weekly) in sight, not behind
  its ⓘ.
- **Views found in the command palette, Costs' view kept, and a modified click on "Its claims on Costs"** (#452): the
  palette found nothing for "heatmap", "what you paid" or "out of pocket", and "journal" only Add's Journal entry. Each
  view with an address is its own entry now (Labs › Heatmap, Timeline › Journal, Costs › What you paid), a title that's
  exactly what's typed ranks first, and Labs opens as charts, the Timeline and Costs in their first view, as their
  addresses do. Opening the app with no # restored Labs' and the Timeline's last view but not Costs'; it does now. "Its
  claims on Costs" took every click, so a Ctrl-, ⌘- or Shift-click opened nothing elsewhere; it leaves those to the
  browser, its address (`#costs?drug=…`) opening the drug's claims in the new tab.
- **The Timeline's search finds a lab draw by its tests, and counts only theirs** (#459): a lab draw was found by its
  panels' names, so "ferritin" or "hemoglobin" listed nothing; it's found by its tests' names too, as the records and
  Labs name them ("platelets" as well as "platelet count"). Under a search that names tests, the line over the list
  counted every value of the draws found, so "psa" said "23 lab draws, 598 results, 8 out of range" when PSA's 23 were
  all in range; it counts those tests' results only, and says which ("23 lab draws, 23 PSA results"; "104 results of
  the 4 tests matching “iron”").
- **Costs' figures fit, its lists scroll with the page, their headings stay in sight, and a picked row shows in forced
  colours** (#456): in a French browser at 1280 px the Overview's "1 002 666 $US" ran past its tile; on the Overview
  and Costs the three figures go one under another wherever one doesn't fit its third. Prescriptions, HSA and FSA by
  year and the charts' tables scrolled inside boxes of their own (taller than a sideways phone's screen); they're in
  the page's scroll now, and a table's column headings stick under the top bar as it scrolls by. In forced colours a
  picked type of care or "What it was for" row looked like the rest and the rows' bars vanished; the picked row is
  ringed and the bars drawn. Switching to What you paid is kept for the next visit at once, not only once something
  else saved. An address naming a drug's claims (`#costs?drug=…`), opened in a new tab or typed, shows them as the
  link's click does: scrolled to, focus in their search. What you paid's ⓘ stays beside its heading at 320 px, and
  offline the medication drawer and Costs' editor say in a line why they can't save.
- **Labs selected at first takes a nickname, panel names keep W/O and lose capital short words, and a lab day counts
  its values** (#458): Settings' Labs selected at first listed nicknames but Add knew only record names, so a nickname
  added a lab that didn't exist under an "Other" of its own, which Labs then dropped. Add takes the name a lab is shown
  by or its record name now, suggests the names shown, and refuses one the profile has no lab by, as Key labs does
  (which takes nicknames too now); within a panel the labs are in Labs' order, the most measured first. A panel's name
  in capitals split "W/O" ("CBC w/O diff") and kept common short words in capitals ("TYPE and screen", "Anion GAP",
  "Probnp"); "W/O" is one word, the common short words are in sentence case, and a word that doesn't read as one stays
  as written ("Type and screen", "Anion gap", "PROBNP"). The importers cut a lab day's line at 160 characters mid-name
  ("…, Hepatic PA"); they cut at a whole name with "…", and a line cut before is shown without the half name. A lab
  day's title counted its reports ("2 lab results" over a Results fact of 11 values, in the drawer, on the Timeline
  and in the Overview's Recent); the FHIR, C-CDA and Epic MyChart importers and the demo count its values, as the CSV,
  PDF and CareSpace ones did ("1 lab results" there is "1 lab result"), and the drawer counts a day imported before
  again once its results are in.
- **Focus stays where it was on Medications and moves with Body's tiles** (#455): Taken on an "Any time" row of
  Medications' Today put focus on the medication's name, where the Overview kept it on Taken: a part drawn again gave
  focus to the first control of the same name in the page, and the Overview, hidden but still there, had one first.
  It goes to the one shown now, on any tab. A Body and activity tile scrolled to its card but left focus on the tile,
  far above on a phone, so the next Tab went back up; focus goes to the card's heading, as the section bar's does.
- **A setting picked just before leaving Settings stays picked** (#457): as the page went, the save still on its way
  failed in the page though its request reached the server, and the page took it as refused. A theme picked just
  before leaving went back in this browser (Light picked, the next page showed dark), the page said offline for a
  moment, and a second unit picked was sent twice. Once the page is being left, a save that fails does nothing more
  there, and nothing queued behind it is sent again.
- **Body and activity's tables a page at a time, Key labs' hint on one line, Today's ⓘ named one way** (#460): a
  card's Table drew every day; on ten years Heart rate's had 3,493 rows, and every card on Table about 64,000
  elements. Each shows its latest 200 rows, with Show more for the next, as Costs' list does. The Overview's Key labs
  had a four-part hint, three lines on a phone and "click" on touch screens; it says the latest draw and the changes'
  date, the rest behind its ⓘ. Today's ⓘ was "About Today" on Medications and "About Today's medication doses" on the
  Overview; it's "About today's medication doses" on both.
- **The command palette's events are the Timeline's, a lab renamed is found at once** (#463): "cbc" listed the lab
  results the Timeline hides inside their draws, in the records' capitals ("CBC WITH DIFFERENTIAL · Lab result"), and
  offered "Search the Timeline" with a count of them all ("254 events in all" for the Timeline's 45). It lists what the
  Timeline shows, a lab result's title as Labs names its panel, and its count is the Timeline's in its period
  ("Everything on file: 45 events", "The last year: 9 events"; on another page, "45 events on file"). Off the records
  page it found a lab draw only by its panels and not its kind, so on Settings "hemoglobin" found the lab but no draws;
  it finds them by their tests' names, as the Timeline does. A lab renamed on Labs wasn't found by its new name until
  the page loaded again, and its old name still found the draws; the search words change with the name.
- **A Timeline search's draws count its tests out of range, the heatmap table keeps its panels' names, and a long
  test name can't fail an import** (#464): under a search that names tests, a lab draw's "out of range" badge, its ▲
  and its tip counted every test of the draw, so "psa" on ten years, its line saying no PSA was out of range, showed
  "2 out of range" and a ▲ on 7 draws; they count those tests' only, as the line does. The heatmap's Table, scrolled
  sideways, showed each panel's heading row as an empty band while the labs' names stayed; the panel's name stays at
  the left of its row too. The importers failed on a lab day whose first test name was 158 or 159 characters long with
  others after it; it's kept whole with "…".
- **A test search counts each draw's own results, and the command palette off the records page counts the Timeline it
  opens** (#470): a lab draw's search words, badge and ▲ came from every result on its day, so with an outside lab's
  Creatinine 1.6 H typed in on a clinic draw's day, "creatinine" showed "1 out of range" and a ▲ on both draws, and
  "wbc" listed the outside lab's creatinine-only one; they come from the draw's own results. Off the records page the
  palette's "N events on file" opened the Timeline on its saved period (Settings' "psa · 23 events on file" opened
  "Events (0)" on ten years); it opens on everything on file, in the kinds the Timeline shows. There it now finds the
  watch's workouts and ECGs, journal entries and cycle tracking's, as the Timeline does ("walk" found nothing on
  Settings), each with its kind's icon, and a lab renamed in Settings the next time it opens. On Getting started its
  events read "Lab draw · 1729327440"; they have dates.
- **Focus follows a pick on Costs, and stays put on Labs' Clear, Defaults and ×** (#462): a type of care, a provider,
  a drug, or a What it was for or Who was paid row picked on Costs scrolled to its list but left focus on the row, now
  above the screen, so the next Tab went back up; focus goes to the claims' heading, or the amounts' first control, in
  sight. Labs' Clear and Defaults, and a chart's ×, left focus nowhere; Clear and Defaults keep it, and × gives it to
  the next chart's ×, or, on the last chart, to that lab in the list.
- **Costs' claims stack wherever they don't fit, and What you paid's hint is one line** (#465): the claims became a
  stacked list under 680 px of box, but in a French browser they need about 720, so from 748 to 776 px the table ran
  past its card and the page scrolled sideways. The table's width is measured, and it stacks wherever it doesn't fit.
  What you paid's three-sentence hint says where the amounts came from ("From a finance export and claims' shares");
  the export's date and what isn't counted are behind its ⓘ.
- **Costs' claims stack as they're drawn, a claim's row stays in sight as the drawer closes, and What you paid's hint
  is one line with all its sources** (#467): since #465 the claims stacked a frame after they were drawn, so Show more
  on a phone left the claim it focused 300 to 4,500 px below the screen, and a claim opened as the drawer docked in a
  French browser ended under it; they stack in the frame they're drawn. Closing the docked drawer at 1300 or 1400 px
  gave focus to the claim's row, then laid the page out wider with that row above the screen; it's brought into
  sight. With a payment typed in, the hint was two lines at 390 px; it names the three shortly ("From payments typed
  in, an export and claims"), in full behind its ⓘ.
- **The Overview's Today keeps a medication's name readable once a dose is logged** (#468): each dose logged today was
  added beside Taken and ⋯ on a row that couldn't wrap, so the name was squeezed a word a line under them, to nothing
  with two doses at 900 px or six at any width. A row with doses logged wraps them under its name, as the Medications
  tab's does; a row with nothing logged is still one line.
- **Labs on a phone: the heatmap's table shows its values, its dates stay on top, and Clear stays in sight** (#469):
  the table's lab names took 256 px, leaving 14 px for the values at 320 px and 84 at 390, so no date's column was
  ever seen whole. On a phone the names wrap, the ✎ and ? together under them, in a column of about 40% of the box.
  Scrolled down, the values showed on top of the dates; the dates are on top. On a phone held sideways, Clear after ×
  on the last chart shrank the page and left the focused Clear above the screen; a redraw that moves the focused
  control out of sight brings it back. The empty charts said "Pick lab values on the left", where on a phone the list
  is above; they say "in the list".
- **The heatmap shows each draw's result on a day with two, and opens the draw that holds it; the Timeline's line
  counts a draw's own results under a search** (#471): with an outside lab's Creatinine 1.6 H typed in on the day of a
  clinic draw whose Creatinine was 0.89, the heatmap showed only the 1.6, in its grid, tip and table, and its cell
  opened the clinic's draw. The cell holds both side by side, each coloured and marked by its own range, each's tip
  saying the other; each opens its own draw; the table gives both, each with its time. Under "metabolic", listing the
  clinic's draw only, the line said "7 results …, 1 out of range" from the 1.6 on its day; it counts the listed draws'
  own results, as their badges do.
- **Journal entries after the latest record are in the Timeline's period, the palette leaves your period as it was,
  and a profile with only a journal shows it** (#472): the periods end at the latest record, which was the latest
  import's or the watch's, so a symptom logged after the last import was outside "Last 2 years" ("Events (0)") and,
  two weeks later, outside All too; the journal's and cycle tracking's entries count, as soon as they're saved.
  Following the palette's "Search the Timeline" from another page saved All as your period for every tab; it shows
  everything for that visit and keeps yours. Its count said "0 events" for "walk" with the walking workouts listed
  above it; it says "· 65 workouts, not listed", as the line over the list does. A profile with journal entries and
  nothing imported said "no records yet", and the palette found nothing there; it opens on the Timeline's Journal view,
  a first entry saved there shows at once, and the palette finds its entries.
- **Costs: a payment's editor opened on a sideways phone keeps its date in sight, and a claim opened as the drawer
  docks is in sight whole** (#473): Enter on a payment's date opened an editor taller than the window and lined its top
  up with the window's, so the date that had focus went 10 to 34 px above the screen at 568×320; the date's row comes
  into sight first, then as much of the editor under it as fits. A claim opened as the drawer docked at 1300 or 1400 px
  brought only its name into sight, at the window's bottom edge, its date, provider and amounts cut off (42 px of a
  stacked row in a French browser); its whole row is brought into sight.
- **Links that widen the view leave yours saved, and All lists an entry dated ahead** (#475): a medication's "Its
  claims on Costs" (and its address) saved All as your period, on every tab and after a reload, when its claims were
  outside a saved 30 days or a zoom; the Overview's "All N on the Timeline" for immunizations saved All and
  immunizations alone as the Timeline's kinds. Both show what they link to for that visit and keep your period and
  kinds. All ended at today, so a note dated next year was listed under no period; All runs to the latest entry,
  however far ahead, and the other periods still end at the latest record.
- **A profile with nothing imported leads with Get started, one with only a phone opens on Body and activity, and the
  first entry's save says so** (#477): with a journal, the "no records yet" card and its Get started had gone, and
  nothing on the page led to Upload or the guide; the Overview opens with the guide, Upload files, Connect a phone and
  Type records in, whatever there is of a journal or a watch. A profile with a phone connected and nothing imported
  said "no records yet", even at Body and activity; the watch's data counts as its records, and it opens there. The
  first entry on an empty profile reloaded the page with focus nowhere and nothing said; it opens the entry in the
  drawer, as a save with records does, and says "Entry saved." The palette's line for a search says "with these
  filters", as the line over the list then does.
- **On phones the heatmap fits its box, chart tips stay on the screen, and What you paid's dates stay clear of its
  headings** (#476): at 320 px the heatmap's grid was laid out 320 px wide in a 270 px box, so its right 50 px (the
  latest columns, and a month's label) couldn't be seen, scrolled to or tapped; it's laid out in its box's width. A
  chart's tip that didn't fit right of the pointer went left of it with no limit, 128 px off the screen's left edge
  from a heatmap cell at 320 px; tips stay 8 px inside the screen, above or below the pointer where they fit on
  neither side. On a phone held sideways What you paid's headings wrap to 63 px, past the 40 px its dates were kept
  clear of, so Shift+Tab up the dates, or the editor's Close, left a date under them; the dates are kept clear of the
  headings' measured height. On the ten-year All at 1400 px, a day with two draws split its cell into parts too narrow
  for a ▲, with no word of it; the legend's "zoom in" hint shows then too.
- **A new account's first journal entry opens, a year typed wrong doesn't squeeze the charts, a link's kinds stay on
  the Timeline, and a tap on the heatmap reaches its cell** (#479): on a new account's empty profile, Add → Journal
  entry (and Log a dose) was sent to the guide before its form could open; an address naming Add's action skips the
  guide. A journal entry dated 2207 ran All to 2208, ten years squeezed into each chart's left edge; the person's own
  entries move All's end no more than a year ahead, and the date asks for no later. After the Overview's "All N on the
  Timeline" for immunizations, Labs drew no medication lanes or journal marks though they were ticked, for the rest of
  the visit; the kinds are the person's again once the Timeline is left. The heatmap's month lines, drawn over its
  cells, took over half the taps on a phone's ten-year All; they take none. A profile with no hospital stays isn't
  offered them on Body and activity.
- **A year typed past the journal date's limit is refused, the heatmap's month lines stay under its colours, Escape
  after the palette keeps focus, and Costs' notes keep their line** (#481): the journal's date limit only bounded its
  picker, so 2207 typed in still saved, then was listed under no period; the entry and symptom-group forms say to
  check the year, and the server refuses a date more than a year ahead. On a phone's ten-year heatmap the month lines,
  drawn over sub-pixel columns, hid a month's first draw and its out-of-range colour; they're drawn under the cells,
  and the latest month is named on the axis. A record opened from a tab's link at 1400 px docked the drawer, which put
  that tab under More; Escape left focus on the page once More went, and now it's back on the tab. Costs' largest
  group's bar squeezed its note onto two lines; the bars take what the note leaves.
- **Costs' bars share one scale again, and the heatmap names its latest month** (#483): sized against what each note
  left, a row's bars stopped comparing with the next (Vision's $6,963 shorter than Procedures' $6,961); every row's bars
  run the row's whole width, with the note under them. On ten years the heatmap's latest month was still left
  unnamed when it fell close to the label before it; it's always named now, the one before it dropped.
- **The heatmap's axis labels don't meet, and What you paid's notes keep their line** (#485): in a period with one draw
  day the latest month was pulled back over "Draw date" ("Draw dateOct 26"); it stays at the grid's start, the axis
  as wide as it needs. Labels are spaced by their measured width too, so French ones ("sept. 25oct. 26") don't meet.
  What you paid's What it was for and Who was paid put each note under its bar, as the claims' lists do, so it no
  longer wraps on a phone.
- **Type records in: kinds as chips, and real date pickers** (#285): "Add a record" was a list of 22 kinds and an Add
  button, and other kinds' forms went in above the lab results. Each kind is now a chip, in five groups (results and
  visits, medications, home readings, money, documents), and adds its form below the ones before, lab results' too.
  Dates and times are the browser's date and time pickers instead of text typed as YYYY-MM-DD; lab rows pasted from a
  spreadsheet keep its dates (10/25/2026, 8:30 AM), shown in the pickers once read. Height is typed in About this
  person, where its history is, and no longer among the kinds. A lab result's row fits its card at every width: one
  line where there's room, two beside the sidebar (from 761 to 900 px it ran out of its card), four on a phone.
- **The clinician's page prints each history with its test, its section bar reaches every section, and ten years fit**
  (#491): printed with every history open, a history went to the next page whole, leaving its test's row alone at a
  page's foot, and its pages didn't name its test; now a history breaks across pages, each naming its test above its
  columns, and no table's first or last row is left alone. With eight sections the bar's chips ran past its edge with
  no scrollbar, so a mouse couldn't reach the last; they wrap on a wide screen now, and scroll with a thin scrollbar
  for a mouse where they don't. On a phone held sideways the header scrolls away and the bar sticks at the top, not
  61 px below it. The title is in the pages' title style; **Open every history** is pressed only while every history
  is open; and the bar no longer marks a section that's out of sight. Visits, procedures, costs and the home readings
  show their latest 20 when there are more than 40, saying how many there are, with **Show all**: a link to ten years
  with every section was 162,286 px at 1400 px, and is 9,812.
- **The visit summary's preview says when it fails and cuts nothing, setup names the records after you, and every
  password field has Show** (#492): a first preview that failed said nothing (its message was in the hidden pane); the
  pane is shown with it, and a later failure leaves the last preview dimmed and marked "Not up to date". Beside the
  options the notice was there twice; it's at the preview's foot alone, and the trends no longer run past the pane (a
  trend's day under its value, its range breaking after the dash) or cut the visit chosen ("Dr. Avery Lir"; with whom
  is in the preview's For line). What a share link's holder will see is said once as the form opens, not read out again
  at each key typed in Name, and the panel lost its old left border. Setup with the name left empty names the records
  already on the server after your username, as its hint says, instead of leaving "My records"; passwords that don't
  match stay as they were, shown if they were. Account's password change, turning off two-factor sign-in, adding a
  passkey, Admin's check of who you are, a source's client secret and a Health Link's passcode have Show too.
- **Dropping files: focus clear of the review's bar, a form's file field keeps its own drop, and focus kept after Add
  or Cancel** (#489): in the drop dialog the review's Add bar hid what had focus (the dialog's body, what scrolls
  there, had no room kept for it), and on a phone it floated 85 px above the sheet's foot, clearing tabs a dialog
  doesn't show. The room kept for the bar is now measured from the bar itself, in the dialog and on the page (a
  two-row bar on a phone hid a focused box by 6 px), and the bar sits at the dialog's foot. A file dropped on a form's
  own file field (a document typed in, a journal entry's photos) goes into that field instead of becoming an import.
  After Add or Cancel, focus is on the line saying how it went, not lost with the button. One file that isn't a zip
  no longer shows an Unpacking stage.
- **Sources' review: no Add into a profile left behind, previews read again, one count of what's already here**
  (#490): a review left in Upload files stayed when another profile was chosen, its Add still saving into the first;
  it's put away now, waiting in its own profile's Waiting for you. A preview left open while the same file was saved
  still said "6 new" and "Ready to review"; the server reads a preview again once the profile's records have changed,
  so it shows them as already here, and a review open on the page is drawn again when another import of the profile is
  saved. Waiting for you lists the latest five, then "Show N more". A review opened from it is titled by its format,
  not "Import". The bar and the list of what's already here count it the same way (a lab draw no longer counted, nor
  offered, beside its own results), a test's duplicates are dated from the first to the last, and the saved card
  counts as the review does. Sources' empty Overview has its sentence centred under its picture.
- **One pattern each: card heads, setting rows, empty lists, help kept to a line, adding a person, and walk-throughs'
  steps** (#494): a setting row's name now starts level with its control's top (with a QR code first, Account's name
  sat 200 px down at its foot). Every card's head is its heading and a line of hint, its first rule right under it:
  Account's cards, Units, Milestones, Tabs, Offline records and Install moved the hint out of the row's name, Calendar
  feed's choices got their rule. Share links, Passkeys, Backups, Lab name matches and the rows of Lab names, Result
  sources, Workouts and Milestones say what would be there when empty, as the other lists do. Upload files' iPhone
  steps, Cycle tracking's "What deleting reaches", Backups' "How many to keep" and each vendor's notes in Admin's
  walk-through went behind a disclosure or an ⓘ. Admin's Create account is a setting row, as Share with someone is;
  its walk-through uses Phone setup's step cards.
- **One Copy and one QR code, the palette finding what Redesign 6 added, and cycle data's deletion confirmed as other
  deletions are** (#495): every Copy (Phone setup, a new share link, the calendar feed, Admin's walk-through and its
  return address, Find your provider, two-factor's key) is one control: named for what it copies, "Copied" on itself
  and said, back to "Copy", and selecting the value where the browser keeps the clipboard from the page (Admin's return
  address copied silently, a share link's said "Copied" for good). Every QR code is our own encoder's, behind a "QR
  code" button where it's a choice: a new share link's too, and the calendar feed's address has one now. Two-factor
  sign-in's is drawn in the page from its otpauth address, so the server no longer draws one and segno is no longer a
  dependency. The command palette finds Phone and watch for "iphone", "apple health" and "health auto export", and
  Accounts for removing, deleting or disabling an account and for requiring two-factor sign-in. Deleting cycle data
  and turning cycle tracking off are in a danger zone that asks for the profile's name, as deleting a profile does.
- **Focus stays in sight after Remove, Share, Revoke and Sign out, through Admin's "Confirm it's you" and the danger
  zone, and Share links has one ⓘ** (#493): Sharing's Remove and Share, Share links' Make the link and Revoke, and
  Account's Sign out left focus on the page, their button gone with what they changed. Focus goes to the next row's
  button (else the one before's), to the list's heading when none is left, to the box to share with someone else, and
  to the new link's Copy. Admin's accounts put focus back on the row's ⋯ after "Confirm it's you" and after its Cancel,
  too. The danger zone keeps focus in its name box while it runs, so a removal that fails or a question about who takes
  over leaves it there; an account removed meanwhile drops from the list and the picker. On a phone the zone opened
  comes into view whole, its red button clear of the tabs. Share links gained an ⓘ at each role change; it keeps one.
- **Admin's one-time password shown where it's seen, focus kept in sight after "Confirm it's you" and two-factor's
  buttons, and the palette and empty lists caught up** (#499): a new account's or a reset's one-time password, shown
  once, was written under the list of accounts, 1,500 px out of sight on a phone with 17 accounts; it's now under
  Create an account with its Copy, which has focus, in view. After "Confirm it's you" and its Cancel the account's ⋯
  is brought into view; Create as an admin left focus on the page, and its Cancel says why beside the form. Two-factor
  sign-in's Cancel, Confirm and "I've saved them" left focus on the page: it goes to Turn on, the recovery codes and
  the card's heading. The remove-an-account zone picked from its own list comes into view on a phone. The command
  palette finds Accounts for "create account" and Cycle tracking for "delete cycle data" and "turn off cycle". Outside
  connections' empty lists and Set up a source with no sources say what would be there.
- **Records in: a review drawn again keeps what was typed, a re-upload counts as already here throughout, and the drop
  dialog's table, links and drops behave** (#497): a review drawn again (another review's Add, Review from Waiting for
  you) lost the series typed and the boxes ticked; it keeps them, and a lab name it asked about is still asked, saying
  a series of its name is in the profile now, so Review in Waiting for you brings a review open in Upload files as it
  was. An Apple
  Health export uploaded again offered its days of activity and workouts as new ("Ready to import", "Add all of this",
  then "Imported … 1 workout"): a wearable's data already in the profile counts as already here, is named in the list
  of duplicates, and isn't saved again; the allergies and problems it counts as already here are listed too. A review
  read again plans its lab names again, and none is asked about whose results are all in the profile. The toast after
  saving names the largest kinds first ("Imported 12 lab results…"). The lab-name table's header no longer sticks over
  its rows in the dialog, and the dialog closes when its "See them on the timeline" or its toast's Open Labs goes to a
  tab of the page under it. A card put away for another profile says nothing as it goes. A folder or several files no
  longer show an Unpacking stage: only a zip has one. Files dropped while another dialog is open no longer open in the
  browser in place of the page.
- **Records in: the dialog's links change the tab from "/", a wearable's new data counts as new, a review drawn again
  keeps its lists open and focus, and Undo forgets the lab-name matches it made** (#500): from "/" or "/?profile=N",
  where sign-in lands, the drop dialog's "See them on the timeline" and its toast's Open Labs loaded the whole page
  again (a file still sending asked "Leave site?"); they change the tab only. A later Apple Health export with one more
  day of steps and a workout said "0 new" in its review's bar, and its dates left that day out: a wearable's new and
  already-here data count in the bar, and the review's and the saved card's dates take it in. A review drawn again
  closed its list of duplicates and put focus on the card: each list keeps its state and focus goes back to the same
  box or summary. A lab name matched by hand outlived its import's Undo, on every profile: undoing an import now
  forgets the matches its review made, unless another import has been saved with them since or an admin changed them,
  and the Undo question says so. An empty profile's page no longer logs an error when resized across 700 px.
- **Records in: a redraw keeps focus on Cancel, an empty profile keeps its Undo, one count of what's already here, a
  half-typed series left alone, and focus after Undo** (#504): with focus on a review's Cancel, another review's Add
  drew it again with focus on its Add (the next Enter added it), or on nothing where it had nothing to add; focus stays
  on Cancel. An empty profile's page loaded again once the drop dialog closed after an Add, taking the toast's Undo and
  the dialog's other reviews with it (and asking "Leave site?" while a file was sending); its records are drawn in
  place. A later Apple Health export's bar said "10 already here" and its list "7 duplicates": both count its days of
  activity and workouts. A series half typed came back from a redraw marked "No series by that name"; only a change of
  your own marks it. After the toast's Undo, focus is on the card's "Undone." line, not the next toast. The Undo
  question, the toast's and Import history's alike, counts the lab-name matches it forgets as it's asked, so one
  another import has used since isn't said to go.
- **Sharing and setup keep focus, the clinician's page prints its heads with their rows, its section bar is two rows
  at most, and a link sends a long section's latest rows** (#498): Share links' Cancel, Sharing's Leave and a wrong
  setup code left focus on the page. Cancel puts it on New share link, Leave on the page's heading (the next profile's),
  and a refused setup on the field it's about, marked invalid and selected (the setup code for a wrong one). Printed,
  Lab results' head is no longer left at a page's foot with no row under it: a table's head goes with its first row,
  and a section's heading and hint with its table. The section bar wrapped to three or four rows, stuck under the
  header (128 px at 1400×900, 193 px at 1400×501); it's two rows at most now, scrolling sideways beyond them with a
  scrollbar, and under 700 px tall it scrolls with the page. A share link sent every claim and up to 1,000 readings of
  each home measure, cut only on screen; the view sends a long section's latest 20 and how many there are, and Show
  all asks the server for the rest, logged in the profile's activity as a view of that section (a ten-year link's view
  went from 877 KB to 460 KB). Setup's two Shows are named apart ("Show repeated password"), and its note says the
  first account owns the records already on the server only where there are some.
- **The clinician's page keeps a chip Tab reaches in sight, sticks on phones, prints without half-empty pages, and
  setup marks the field it means** (#501): Tab reached section chips only partly in the bar's view ("Jou"); a chip
  given focus now scrolls wholly into it. The bar stopped sticking on phones held upright (375×667, 320×568): it scrolls
  with the page only where it's two rows under 700 px tall, or on a phone on its side. Printed with histories open, a
  test's history went to the next page whole with its row, leaving pages up to 420 pt short; a history now starts on
  the page it's on. Show all keeps focus while it loads, saying "Loading…" and any failure in a live line, and no longer
  pulls focus to the new rows once you've moved on. Setup's refusal of a password built from the username marked the
  username (its message names it); the server now names the field, and each send clears the last one's marks. Share
  links' list on a phone puts a cell on each line (dates broke word by word and Revoke a letter a line); a new link's
  QR code (and two-factor's) is brought into view as it opens; and with no profile left the top bar has no records
  tabs.
- **Settings, Account and Admin: two-factor's message cleared, a source's test kept, focus kept after Remove and Make
  owner, the palette's missing words, and Admin's messages beside their rows** (#502): recovery codes shown after a
  wrong code kept "That code doesn't match" red under them; they clear it. Set up a source's Test this connection, in
  the walk-through and in a row, erased its own result when it worked and left focus on the page; both stay. A row's
  Waiting for review, Review done and Remove keep focus on that row's button, or the next source's Test once it's gone,
  and Remove asks first. Passkeys' Remove and Make owner put focus on the next row's button, else the one before's.
  The command palette finds a word typed in the plural ("codes" finds "code"), and Two-factor sign-in for recovery
  codes and turning it on or off, Passkeys for adding and removing one, Where you're signed in for "sign out
  everywhere", and Accounts for "one-time password" and "make admin". An account's "Not done" or refusal is said in its
  row, in sight, and goes when the next change starts (it was under the list, 1,285 px down on a phone). A one-time
  password shown goes once its account is removed, disabled or renamed.
- **Sharing and first run: printed Latest results heads each page, no records tabs with no profile anywhere, setup's
  and sign-in's reason beside the field, and the links list at tablet widths** (#505): printed, Lab results' Latest
  results table had its column names on page 1 only (since #501); they head each page it spans again, its histories
  still breaking where they fall. With no profile, the records tabs were still on Sources (and import.html and
  providers.html, which go there) and the guide's New profile; the top bar hides them on every page now. A refused
  setup or sign-in puts its reason under the field it marks, which it describes, and brings the label, the field and the
  reason into view together (on a phone the reason was under Create account, out of sight). Share links' list ran its
  dates a word a line at 768 px, beside the sidebar; each date is kept whole, and the list is a cell a line wherever it's
  too narrow for that, by its own width. Show all loaded after you've moved on says so, and Latest results' count is
  written as the page's others are ("5,432 results").
- **Sharing and first run: print without three-quarters-empty pages or two heads on a history's pages, the links list
  as a table at 600–640 px, times kept with their AM or PM, focus kept after a failed passkey sign-in, and the share
  page's tables on phones** (#509): printed with every history open, a year of visits, lab results and medications on
  ten years of records left a page 608 pt short, and a page holding only a history had Latest results' column names
  above the history's own. Each open history now prints between tables of Latest results' rows, each with its column
  names, and goes back after. Share links' list stacks by its own width alone: at 600–640 px it's a table again. A
  time keeps its AM or PM on its line ("7:15 / AM") in the list and on a share link's page. A failed passkey sign-in
  leaves focus on its button, the reason under it in view (focus fell to the page). On a phone the share page's
  Visits, Costs and Appointments are a cell a line, as the links list is (Details ran a word a line at 320 px).
- **Sharing and first run: print keeps a renamed test with its history, histories' Flag at 320 px, the share page's
  tables where they fit, one h1 with no profile, and smaller things** (#514): printed, a test its lab names otherwise
  ended a page with its row and "Named “…” on its reports.", its history starting the next; they stay together. A short
  history (six results or fewer) prints in its test's row, so Latest results' column names come once a page on a
  six-month link, not above each test's row after a history. At 320 px an opened history's column names wrap, its
  dates and ranges kept whole, and its Flag column is in view (it was past the box). The share page's other tables stack
  a cell a line by their own width, as the links list does: at 600–640 px they're tables again (a claim was 250 px
  tall). The records page keeps its one h1 with no profile and on an empty one. A passkey at the second step that took
  too long puts focus on the password, as Sign in does. A hospital stay's kind isn't said twice in Visits, and the
  visit summary's preview keeps each range whole ("13.5– / 17.5" at 1200 px).
- **Settings and Admin: the palette sends account searches to Admin, Set up a source keeps a new source half typed in
  and a row's Waiting for review, the palette's missing words, and Make owner's last message in sight** (#506): "remove
  account", "add account" and "new account" opened Account's Passkeys or Two-factor sign-in, found by the page's name;
  where something is counts for less than its own words now, so Admin's Accounts comes first. Another source's Test,
  Waiting for review, Review done or Remove emptied a new source half typed in; they draw the list only. A source open
  in Change takes its row's new Waiting for review, which Save undid. The palette finds "-ies" as "-y" ("activities",
  "histories", "directories", "entries"), Accounts for "make owner" and "profiles without an owner", and Connected-source
  apps for "test connection" and "remove source". Giving the last profile without an owner its owner says so where the
  list was, with focus on it (focus went to the card's heading, the message 2,000 px under it on a phone).
- **Records in: an Undo tells the page, Waiting for you's saves reach Import history, the saved card's one count, and
  one Undo question** (#508): a toast's Undo changed only its card. On the records page the import's records stayed
  (an empty profile kept its tabs until a reload), and with the upload dialog closed focus went to the "Undone"
  toast's ✕; the records are drawn again in place now, an empty profile's card comes back, and focus goes to its next
  step or the tab's link. On Sources, Import history kept offering "Undo this import…", which then failed "No such
  import"; on the guide, step 2 still said "The records are in". Wherever an import is saved or undone, Import history
  and the guide's steps are read again, so a save from Waiting for you (or typed in) is listed at once. A later Apple
  Health export's saved card said "7 duplicates skipped. 2 days of activity data and 1 workout already here" after its
  review's "10 duplicates"; it says "10 duplicates skipped, 2 days of activity data and 1 workout among them." The
  Undo question is one wherever it's asked, typed-in records' toast included ("Undo what was saved?" before), of the
  import as Import history lists it: the files uploaded for it only when there were some (the toast always said so),
  and one count, a lab draw not counted beside its results ("1 lab draw, 1 lab result" in Import history's, "1 lab
  result" in the toast's).
- **Settings, Account and Admin: Make owner's replies in sight, no stale "Saved" beside an empty source form, Passkeys
  at 320 px, and the palette's missing words** (#510): Make owner's replies were said under the accounts list, under a
  phone's tab bar while focus stayed on Make owner; a refusal is said under its row now, and a profile given an owner
  where its row was, both in sight. Set up a source's "Saved …" stayed once its source was removed from its row, beside
  an empty Add a source form, and once Change opened another; the form clears it whenever it goes to another source or
  back to Add a source. At 320 px Passkeys' Rename and Remove broke a letter or two a line and the table ran past the
  card; on a phone a passkey's name, its dates and its buttons each take a line. The command palette finds Share links
  for "remove share link" and "delete share link", People's Who has access for "remove person", "remove member", "make
  editor" and "change role", and Connected-source apps for "client secret", "client id", "issuer" and the vendors' names.
- **An import's id is never used again** (#512): the next import after undoing the newest got the undone one's id, so
  Import history listed several imports as one id, and a toast's Undo left from before undid the later import. Ids
  count on from the highest there has been (schema version 37 makes the imports table again, every import and what
  points at it kept), and an Undo names the import asked about, so another one is refused.
- **Records in: an Undo done elsewhere reaches the toasts, the other reviews, the hub and the drawer, and typed-in
  records counted once** (#513): an import undone in Import history left its toast's Undo, which asked and then said
  "No such import"; its toasts and saved cards say it's undone now, with no Undo. Another review of the same rows still
  said "All duplicates · Nothing to add" after the import was undone; it's drawn again, and can add them. Sources'
  Overview didn't change after a save from Waiting for you or an Undo ("2 imports" stayed); it's read again. On the
  records page, a record open in the drawer stayed there, with its pencil, ⋯ and Source link, once its import was
  undone; the drawer closes. One typed Ferritin result read "2 events, 1 lab result in 1 test" in Import history and
  its Undo question; it's "1 lab result in 1 test".
- **Settings, Account and Admin: removing an owner's message in sight, Make owner's typing kept, Outside connections up
  to date, and the palette's last gaps** (#515): removing an account that alone owned a profile left its message below
  a phone's screen and focus on the zone's picker under its tab bar, as the profiles without an owner were listed again
  over them afterwards; they're listed first now, and the message and the picker brought into view. Each account's
  action (Disable, Enable, Reset password, Make or Remove admin, Create, Remove) emptied every username typed or picked
  in Make owner; that list is drawn again only when it changed, and then only the rows that did. Outside connections
  kept saying no source was set up until a reload; it's read again once a source is saved, tested, changed or removed.
  The command palette finds Connected-source apps for "delete source" (Cycle tracking came first), Accounts for "enable
  account", and Sources → Portals and health plans for "mychart", "connect mychart" and "connect epic", for anyone who
  can connect a profile (only an admin's Connected-source apps had them). At 320 px Where you're signed in broke "Nov 21,
  / 2026, 8:37 / AM"; a time keeps its AM or PM and a date the comma after it, so it's the date, then the time.
- **Account and Admin: Passkeys at tablet widths, focus and messages after adding or renaming a passkey, and the
  palette's common words** (#519): above 640 px Passkeys sat beside their name in a narrow column, so at 660-740 px the
  table ran past the card (the page scrolled sideways at 660 and 680 px) and a date took four or five lines. The list is
  under its name now, the card's width, its buttons on a line of their own where it's narrow; a date takes two lines at
  most, and Where you're signed in's Sign out one ("Sign / out" at 660 and 960 px). Adding a passkey dropped focus to
  the page and said "Added …" under the form, below a phone's screen; focus is on the new passkey's Rename, its
  message under its name, both in sight, and Rename's reply is under its row's name too. The command palette finds
  Password for "new password", "reset password" and "forgot password", Passkeys for "rename passkey", Where you're
  signed in for "logout", and Connected-source apps for "redirect", "redirect uri", "return address" and "new source".
  Outside connections no longer keeps a failed load's message beside the list once it loads.
- **Sharing and first run: one h1 on Sharing with no profile, sign-in's passkey step says what's needed, a side
  effect's medication on the share page, and smaller things** (#518): with no profile, Sharing's only h1 was in a
  hidden block; its card's heading is the page's h1 now. Making a profile is "Create a profile" on Sharing, Sources,
  the records page and the guide ("Make a profile", "Create the profile"). After a correct password, an account whose
  passkey is the only way on heard "Use a passkey" alone; the step says "Password accepted. Use your passkey to finish
  signing in.", as the button's description too, and "Use another account" goes back to the username (only a reload
  did). A share link's journal shows the medication a side effect is about ("Side effect: Nausea · Ondansetron 8 mg
  tablet"), and the Journal section says so. At 320 px a history's "▲ High" kept its ▲ on a line of its own; a flag
  stays whole, at the size of the history's column names, its columns a little closer so Flag stays in view. An empty profile's records page, and the page with no profile, are titled for what they say ("Ben: no
  records yet · Sanguity"), not "Sanguity" alone.
- **Sharing and first run: sign-in's passkey step where passkeys can't work, Enter on it, the journal's medication
  wording, the widest flag at 320 px, titles that follow the page, and the visit summary's preview beside the sidebar**
  (#523): an account whose passkey is the only way on, at a plain-HTTP address or in a browser without passkeys, was
  left after its password with nothing to press and focus on the page; the step says passkeys don't work there and how
  to sign in instead (its https:// address, another browser, or another account), with focus on it. Enter in that
  step's username sent an empty code, answered "That took too long", and emptied the password; it does nothing now.
  The Journal section says "the medication an entry is linked to", as a symptom's is sent too, not only a side
  effect's, and a medication's name moves to the next line whole ("Allopurinol 300 / mg tablet" at 320 px). A
  history's flag is beside its result, under it where there's no room: "◆ Abnormal" in a Flag column of its own put
  every history at 320 px past its box. After leaving your last profile, Sharing's title and address name none (they
  kept "Sharing: People" and ?profile=), and a share link's # changed to one that doesn't work says so in the title,
  not the profile shown before. The visit summary's preview ran its tables past its pane at 768–1100 px; its cells wrap
  there, and a row is a card where even that doesn't fit.
- **Records in: typed problems, appointments and payments counted, the drawer closed on an undone appointment, Type
  records in's line after an Undo, and times kept with their AM or PM everywhere** (#517): a problem, an upcoming
  appointment or a payment typed in was "No records" in Import history and its Undo question, a vitals entry "3 lab
  results in 3 tests"; each typed import now says what was typed ("1 problem or diagnosis", "1 upcoming appointment", "1
  payment", "1 vitals entry"), as its save counted it. An upcoming appointment open in the drawer stayed there once its
  import was undone; the drawer closes, as for a record. After Import history's Undo, Type records in still said "Saved
  1 result. See them on Labs" and the toast still offered "Open Labs"; the line says it's undone and the toast's link
  goes with its Undo. Times on the Sources hub, in Import history and in Passkeys broke before their AM or PM at some
  widths ("10:06 / AM"); every time the app writes keeps it, on every page.
- **Two refreshes of one waiting preview no longer collide on its file** (#521): after a save on Sources, the open
  review and the Overview could read the same preview again at once, and one failed on the file both were writing,
  so the review could be drawn from its old counts. A sealed file is written through a temporary name of its own, a
  preview is read again one request at a time, a cancelled or saved preview's file no longer comes back if that
  lands while it's being read again, and the Overview reads its waiting previews again only while it's shown.
- **Records in: an older toast's Undo leaves the latest typed save's line, imports from the drop dialog draw their
  watch data and cycle records, same-result times in the person's format, and toasts that leave** (#522): on Type
  records in, two saves, then the first one's Undo: the line, which described the second, said "Undone: what was saved
  is gone from the profile."; it now changes only for its own save, and each toast names what it saved ("Saved 1
  result: Sodium."). An Apple Health export added from the upload dialog on the records page, or undone, left Body and
  activity's readings and the cycle records as they were until a reload; they're read again with the records. A
  review's results possibly the same as another source's gave their times in the browser's format and zone, which
  could split "8:31 / AM"; they're in the person's date format and zone, the time kept whole. A toast whose Undo went
  with an Undo elsewhere stayed until dismissed; it now leaves after its 10 seconds.
- **Records in: undone watch readings no longer come back, overlapping redraws no longer double the cycle records,
  and turning off cycle tracking no longer races a preview's refresh** (#526): on an empty profile, an Apple Health
  export added from the upload dialog and undone, then a lab CSV added, drew the undone glucose and temperature
  readings on Body and activity until a reload; they're gone with the import. Two redraws of the records at once (a
  save from the dialog and an Undo, say) put the cycle records in twice; they're drawn once. Turning cycle tracking
  off, or deleting its records, takes them out of each waiting preview one preview at a time with its refresh, so a
  refresh at the same moment can't write them back, and a preview cancelled or saved meanwhile doesn't get its file
  back.
- **Account and Admin: Remove names a renamed passkey, rows removed elsewhere drawn away, the walk-through's result in
  sight, Enter in two name boxes, activity's addresses whole, and one sweep of the palette's words** (#524): after a
  Rename, Remove asked about the passkey's old name. A passkey, a device or a source removed in another tab or by
  another admin stayed listed, "No such …" said out of sight (above the page's top, under the Add form, under a row
  that was gone, with the form still on it); the list is drawn again without it and the reason said where it was, in
  sight, and a source open in Change goes back to Add a source. At 375 px the walk-through's test result was under the
  phone's tabs; it's brought into view. Enter in a passkey's name renames it and in Make owner's "Another account" makes
  them owner. Activity logs split "127.0.0.1" at 768 and 900 px; an address breaks only where it doesn't fit, an IPv6 one
  after a colon. Adding a passkey clears a row's earlier message (two were shown at once), and Rename and Remove sit
  centred in their row. The
  command palette finds each button's and menu item's label on Sources, Sharing, Settings, Account and Admin on its own
  page, for an admin, an owner, an editor and a viewer, with the little words of a label ("this", "all") left out and,
  between equal matches, one with the words typed whole, then one on the page you're on, first. A page's name narrows
  its titles down but finds nothing on its own ("remove account" found Passkeys, "new account" Password, for someone
  with no Admin), "add person" finds Sharing's Who has access, not New profile, and it finds what was missing: "delete
  passkey", "disable" and "reset 2fa", "lost phone", "leave profile", "audit", "failed sign-ins", "qr", and an owner's
  "make owner", "transfer ownership", "give access", "share with" and "stop sharing". Each account's first sign-in no
  longer logs "changed their own setting “Time zone”" and "“Date format”": the browser's own are stored only if none is
  yet, and not logged; a change the person makes still is.
- **Sharing and first run: a made share link kept through a People change, Sources' title with no profile, no passkey
  offered at an IP address, a share page's failed reload, and the visit summary's preview with long names** (#527):
  sharing a profile, changing a role, removing someone or an Undo drew Share links again, losing a link just made (its
  only copy) and a half-filled New share link; they stay, and only the list is read again. Sources, import.html and
  providers.html with no profile were titled "Sources: Overview" and the like; they're "Sources". At an IP address,
  over HTTPS too, sign-in offered "Sign in with a passkey", which browsers refuse there; it's no longer offered (nor
  Admin's "Use a passkey"), and an account whose passkey is the only way on is told to open Sanguity at its https://
  name. A share link whose # changed to one that couldn't be opened (opened too often, or the server out of reach)
  threw and left the records of the link before; its header says why and they go. In the visit summary's preview at
  1200–1230 px a test's name with a long unbroken word ran Trends past the pane, cutting its last column; the word
  breaks in its cell. A share page's "The latest 20 of 1,381." for a measure names its rows ("readings", "days",
  "doses").
- **Account and Admin: accounts and ownerless profiles removed elsewhere drawn away, Set up a source's gone-source
  cases, the check's passkey button only where it can help, Lab name matches' focus, and smaller things** (#528): an
  account removed elsewhere stayed listed, and offered for removal, after its ⋯ action said "No such account." under
  it, as did a profile deleted meanwhile after Make owner said "No such profile."; each is drawn away with the reason
  where it was. A confidential source removed elsewhere while open in Change kept "Kept" in its secret's field, so
  saving it as new was refused; its form asks for the secret again. A row's or the walk-through's Test on such a source
  emptied what was typed in Change, and the walk-through's sent focus to another source's Test; what's typed stays, and
  the walk-through says it there. Admin's "Confirm it's you" offers Use a passkey only where one can work and you have
  one made at that address. Lab name matches kept no focus after Remove or Save; it stays on the row's button, or the
  next row's, and a match removed elsewhere is drawn away. In the command palette "account password" finds Password
  first, "require 2fa" and "remove someone" find something, and a connection's Sync now, Disconnect, Sign in again and
  Fix it find Sources. Install activity's What column at tablet widths was squeezed to a word a line; When breaks
  between its date and its time instead. Outside connections names a source's vendor as Set up a source does ("Epic
  (MyChart)", not "epic"), and a host that didn't answer is said in plain words ("its name wasn't found"), not as
  "gaierror". With forced colours the admin and two-factor badges keep their outline, and three unused rules are gone.
- **Sharing and first run: a made share link kept through New share link, measures' notes naming their rows, counts
  written one way, the passkey wording at 127.0.0.1, and the new profile's title** (#531): pressing New share link
  again emptied the box of the link just made, its only copy, before anything was made, and Cancel didn't bring it
  back; it stays until the next link is made. A share page's note under Blood glucose, Blood oxygen, ECGs, BMI and
  targets said "The latest 20 of 1,064 rows."; each names its rows ("days", "readings", "days and readings" where they
  mix), said by the server with the block. A measure's lead wrote "1381 readings" over "The latest 20 of 1,381
  readings."; leads write thousands with a separator, as do the visit summary's measure headings, notes and PDF. At
  127.0.0.1 (or ::1) sign-in's passkey-only step and Account's passkeys card said to open Sanguity at its https://
  name; passkeys work at http://localhost, which they name, with the port. guide.html?new with profiles already there
  was titled "Getting started: Whose records"; it's "A new profile", as its heading.
- **Account and Admin: the palette's "rename profile" opening the delete row, Lab name matches on phones, Backups'
  schedule unfindable, goneSay's focus out of sight, and stale lines under Accounts** (#532): in the command palette
  "rename profile" found Delete this profile first ("rename" only in where it is); Rename or delete comes first now,
  and "delete profile" still finds the delete row. Backups' schedule ("schedule", "daily backup", "how many to keep"),
  Lab name matches ("lab name change", "forget match") and "change profile name" found nothing; they do, as does every
  field's and segmented control's label on Sources, Sharing, Settings, Account and Admin. On a phone Lab name matches
  broke words ("Chan/ge", "Glucos/e") in a 55 px column; a match's name, where it goes and its buttons each take a line.
  The last profile without an owner, deleted elsewhere, said "No such profile." with focus on the card's heading off
  the screen; focus is on the message. "No such account." and "No such profile." no longer stay after the next action.
  "Confirm it's you" offers a code from an authenticator app only to someone with one, and an unused class is gone.
- **Records in: cycle records keep their ids, and an open review read again once cycle tracking is turned off** (#530):
  cycle records were numbered in order each time they were read, so after an import's Undo another period took the
  undone one's number: the drawer open on the undone period stayed open, and the Timeline marked the other as chosen.
  Each now has an id from its day and kind, the same each time; the drawer closes. Turning cycle tracking on or off,
  or deleting its records, under Phone and watch left a review open in Upload files offering the cycle records ("Cycle
  tracking records 5", counted in its "new"), which Add then saved without; the profile's open reviews are read again,
  as after a save.
- **Records in: workouts' and ECGs' ids from when they started, a review left empty by turning tracking off, cycle-only
  imports counted, wearable readings counted once, and the cycle card's count and focus** (#534): workouts and ECGs
  were numbered in order, so after an import's Undo another workout took the undone one's number and the drawer on it
  stayed open; each now has an id from its start and kind. A review of cycle records only, left open when cycle
  tracking was turned off, said "Ready to import" with nothing in it and was listed under Waiting for you; it says
  nothing is left, and isn't listed. An import of cycle records only said "The files held no records to show." and
  "Imported: nothing new." with no Undo; the card and toast of the person who saved it count them, with an Undo, and
  Import history names its source in place of "No records" (it still doesn't name cycle records to others). A blood
  pressure and a temperature reading counted as 2 days of activity data too ("4 new"); days of activity data are the
  activity metrics' only, said one way everywhere. Phone and watch's "Kept: 2 records" now follows a save or an Undo,
  with separators in the count, and turning cycle tracking on from the keyboard leaves focus in its card.
- **Sharing and first run: the visit summary PDF cutting medication instructions, the made link's box offering a
  revoked link and sitting under the form, Leave for the only owner, counts in other languages, and the loopback
  passkey hint** (#535): the visit summary PDF cut each table cell to one line ("Take 1 tablet every 8 hours as ne…");
  cells wrap, a row as tall as its tallest cell, and a word too long for its column is broken, never cut. A made share
  link's box kept its Copy and QR code once that link was revoked; it says so, with nothing to copy, and it names its
  link ("“Dr. Rivera” is made."), sitting above New share link, so an opened form is under it, not over 1,000 px
  above it. Leave for a profile's only owner asked "Leave Ben?" and was then refused; it says why at once, in sight
  above a phone's tab bar. In a German browser a measure's lead said "1,381 readings" over "The latest 20 of 1.381
  readings."; the share page and the summary's preview write the server's counts as their own, and the glucose
  table's "CGM: n" and "Meter: n" and targets' "4 of 62 readings above it" have separators. At 127.0.0.1 the
  passkey-only step and Account's passkeys card named http://localhost even when the account's passkeys were made at
  another name; they name where they were made, and sign-in's addresses are links.
- **Account and Admin: Lab name matches in its card at tablet widths, Backups' check keeping focus, and Turn off
  two-factor for a passkey-only account** (#536): from 762 to 804 px Lab name matches with a match's Change open ran
  past its card, its Change and Remove outside it and the page scrolling sideways; wherever its columns don't fit the
  card, each match is a little card, as on a phone. A match saved a second or more after it was made moved to the top
  of the list, and focus went to another match's Change; it follows the match. How often under Backups, changed while the check was due, left
  focus on the page after the check's Confirm or Cancel; it's back on How often, and Cancel's line no longer says
  "Not saved: Not done: you didn't confirm it's you." Turn off two-factor sign-in told of a phone and recovery codes
  to an account with only passkeys, and never said its passkeys go; it names what's removed, the authenticator app,
  the passkeys or both, and what they'd have lost.
- **Records in: cycle records left behind once cycle tracking is turned off** (#539): an import of cycle records only,
  left in review when tracking was turned off or its records deleted, wasn't listed anywhere but stayed waiting with
  its upload, which still held them; it's cancelled as Cancel would, its upload removed, and an open review of it says
  so. An Apple Health export being read at that moment came to its review with "Cycle tracking records 2", and saving
  it said "2 cycle tracking records" with an Undo though none were kept; tracking is asked again before its review is
  written, and a save counts only what it kept. "What deleting reaches" says which waiting imports go, and how to
  delete an upload that's kept.
- **Sharing and first run: counts rewriting typed text, the passkey-only step at another name, the summary PDF's For
  and Since lines, and Account's passkey hint** (#540): #535's rewriting of counts into the browser's way took any
  "120,135,140" for one, so a dose's note "120,135,140 · took 2,500 IU" read "120.135.140 · took 2.500 IU" in German
  and "12,01,35,140" in Indian English, and "1.096 days · average 96.4%" mixed two conventions. Counts and decimals
  are written one way, the app's own ("1,381", "96.4"), on every page as on the server, and nothing rewrites what was
  typed; dates
  have English month names in every language, in the person's format ("Okt 6, 2026" was the format's order with a
  German month). At a name where none of an account's passkeys were made, the passkey-only step said to use the
  passkey, then pressed, to use a code the account hadn't got; it says where they were made, as links, and the
  server's refusal offers a code only to an account with one. The summary PDF's For, Since and extra sections' lines
  were cut to one ("… · Dr. Alexandra Rivera…"); they wrap, and the preview's For line names the place too.
  Account's passkeys card links the address where they work, to the account page there.
- **Settings, Account and Admin: toasts clear of the changes bar, Backups' check keeping focus from Keep the newest
  and Undo, and the accounts' ⋯ changes said** (#541): toasts were lifted a fixed 76 px above a group bar, so a bar
  wrapped to two lines, or ridden up by their height at the page's end, was under them: at 375 px a tap on Save hit a
  toast's ✕. They're lifted by where the bar really is, and drop below it once there's room. Keep the newest saved by
  Enter, and a toast's Undo, left focus on the page after the check's Confirm or Cancel; it's back on Keep the newest,
  on the Undo or on what the Undo put back, and the Undo's Cancel says "Undo didn't work: you didn't confirm it's you."
  with no "Not done:". Make admin, Remove admin, Turn off two-factor sign-in, Disable and Enable said nothing when they
  worked; each says what it did in the account's row and to a screen reader ("Turned off two-factor sign-in for ben:
  2 passkeys removed.").
- **Records in: an upload holding nothing kept forever, a review cancelled elsewhere left live, an empty import
  saved as tracking is turned off, Undo racing a profile's deletion, and Undo naming deleted cycle records** (#542):
  an upload the server read nothing from (an Apple Health export of cycle records only with tracking off, of only a
  type Sanguity ignores, or an empty one) waited for review with its upload, shown only in the tab that sent it; it's
  cancelled once read, its upload removed, and its card says "Nothing in this upload could be imported, so it was
  removed." Turning tracking off cancels any review left holding nothing, whatever it held, and a confirmed import of
  cycle records only that it catches before it's saved is cancelled the same way, not saved as an import of nothing
  with an Undo. A review cancelled in another tab answered Add and Cancel with "This import was cancelled." while
  still offering both; it says "Cancelled." as Cancel would. An Undo while the profile was being deleted answered 500;
  it's refused as gone. A toast's Undo, once tracking was turned off, named the cycle records it no longer had.
- **Sharing and first run: months, money and times written one way, and no passkey button where it can't work**
  (#543): outside the US, Chromium writes September "Sept" in English, so the summary's preview read "Since: Sept 6,
  2024" beside its PDF's "Sep 6, 2024", and times took the region's clock ("14:05"). Dates and times are written as
  the server writes them, "Sep" and "2:05 PM", in the person's format. Money was in the browser's format ("22,06 $"
  in German, "22,06 $US" in French, beside "1,381 readings"); it's "$22.06" everywhere. An account with an
  authenticator code, at a name none of its passkeys was made at, was offered "Use a passkey", which only said so in
  plain text; there's no passkey button, and where they work is said beside the code's box, as a link. A share link's
  "Opened" count has its separator ("1,381 times"), and sign-in offers a localhost link only on a page at this
  computer's own address (elsewhere, behind a proxy or on another device, it pointed at the wrong place).
- **The changes bar and the toasts: one layer at the foot of the screen, and Password's reply in sight** (#544): the
  page kept focus a fixed 72 px clear of a changes bar, which an error wraps to 150 at 375 px, so fields that took
  focus were under it (85 of About this person's, Backups' ⓘ, its Off at 768 px); and toasts lifted above a bar that
  had ridden up at the page's end covered its last fields, and on a phone on its side, My questions. The bar of
  Settings, Admin and Sharing is fixed at the foot, in its column, with the toasts just above it; the stack takes at
  most 40% of what's above the bar, scrolling within itself with the newest in view; and the page's scroll padding,
  and the room at its end, are the layer's measured height, on every page. A review's bar in Sources sits above the
  layer, in its card. My questions, given focus, is brought into view whole as far as it fits, not just its first
  line. Account's Password reply ("Your current password is wrong.", "Password changed.") was under a phone's tabs
  or below the screen; it's brought into view, focus kept.
- **Records in: a lab name's look-alike no longer filled in as its match** (#546): in the review's lab names to
  match, a name Sanguity didn't know was given a series with a similar name and the same unit, in its box as if sure,
  and Add saved it for every profile: "Vitamin B6" went under "Vitamin B1", "Zorblatt Factor 3" under "Factor 1", with
  their ranges and trends. Only the same LOINC code, or the same name written another way ("VIT D 25-OH", "Hemoglobin
  Whole Bld"), is put in the box; a similar name is a "Maybe: Vitamin B1" beside an empty box, picked only by hand,
  and left empty the results keep their own name.
- **Records in: uploads kept forever by a save of nothing new and by a failed import** (#547): the same file in two
  reviews, one added and then the other, ended "Imported: nothing new." with no import, no Import history row and no
  Undo, and its upload, a full sealed copy of the records, stayed until the profile was deleted; so did the upload of
  an import that failed ("Sanguity didn't recognise these files…") or was interrupted by a stop. A save left with
  nothing new is cancelled with its upload, its card saying "Cancelled. Nothing new to add, so the upload was
  removed."; a failed or interrupted import removes its upload too, unless another import uses it; and the start-up
  tidy-up removes any upload an import read that no import or waiting review holds any more. The security review
  says what's kept and when it goes.
- **Records in: an upload cancelled as empty said nothing aloud, a review saved in another tab left live, and Import
  history's stale Undo** (#548): an upload holding nothing, cancelled by the server while focus was on Choose files,
  said only "Sending… Starting the import…"; its "Cancelled." is said, as a failure is. A review saved in another
  tab answered Add and Cancel with "This import has been saved already." while still offering both; it shows the
  import saved, as Add would. Import history in a tab opened before an import was undone elsewhere asked about its
  Undo, then refused it; it says "This import was undone already." without asking, the row losing its Undo, and a
  failed Undo reads the list again and leaves focus on its Undo, not lost.
- **Sharing and first run: the summary PDF's times on the preview's clock, and the passkey step naming where passkeys
  were made on plain HTTP and at an IP** (#549): the visit summary PDF wrote a reading's time on a 24-hour clock ("Nov
  12 08:30") beside the preview's "Nov 12, 2026, 8:30 AM", for blood pressure, temperature and the medication log;
  it's "Nov 12, 8:30 AM", in the person's format. Signing in on a plain-HTTP page, or at an IP address that isn't
  this computer's, an account that finishes with a passkey was told to open Sanguity at "its https:// address" or
  "its https:// name", which could refuse again; it names where its passkeys were made, a name as a link and
  localhost as "(on the computer it runs on)", and so does the server's refusal, which no longer points a page on
  another device to https://localhost.
- **Settings and Admin: the chosen option readable in forced colours, the sidebar within a short window, toasts off
  the sidebar, and whole toasts in the stack** (#550): the chosen option of a pick-one (Settings' theme and units,
  About this person's sex and height unit, Backups' How often) took the account pages' look for labels, the second
  ink at 500, and in forced colours 2.06:1 on the highlight; it's the ink at 600 as on the records pages, and the
  highlight's own text colour. The sidebar stuck to a window shorter than itself (Admin's 419 px at 844×390), so
  Lab name matches, focused, was below the screen; it scrolls within itself there, focus brought into view in it.
  With no changes bar the toasts sat at the screen's left, over the sidebar's lower links; they sit in the content's
  column, as they do with a bar, and on Sources the page now keeps what takes focus clear of them. The stack, cut at
  its top, showed an older toast's Undo alone; it's as tall as the newest toasts that fit whole, the older scrolling
  into it.
- **Records in: lab-name matches remembered before #546 no longer applied unasked, and a specimen part of a name**
  (#569): a look-alike filled in as sure before #546 and saved with Add ("Vitamin B6" as "Vitamin B1") was still
  applied to every later import and typed result, with no notice. A match remembered then that #546's rule wouldn't
  make (not the same name, an alias, the list's LOINC code or the same name written another way) is to check: not
  applied, a review that would use it shows it as a "Maybe" beside an empty box, saying why, and Admin, Lab name
  matches lists it first, marked "To check", with Keep and Forget. And blood, serum, plasma, whole blood, urine, CSF
  and the like count as part of a name: "Ketones, Blood" (or "Hemoglobin Whole Bld") is no longer filled in as the
  profile's "Ketones" in the same unit, which may be a urine series; it's a "Maybe".
- **Toasts: the stack refitted as each comes and goes, and the palette's results kept in sight** (#570): a fourth
  toast the height of the oldest it sent away left the stack its old height, so a two-line toast showed its last line
  only, its Undo and ✕ cut off (900×500 and 844×390 on Settings, Admin and Account); the stack is measured again as
  each toast comes or goes. In the command palette three Undo toasts took 166 of its 296 px at 844×390, its list a
  line, the option Enter opens out of sight; there they take at most a quarter of the screen, the newest whole, the
  older scrolling into it.
- **Sharing: a measure's tick kept in sight, Download PDF keeping focus, and the share form saying typed readings
  are shared** (#571): ticking a box in "Measures ticked at first" ticked it in the summary too, and the preview above,
  drawn again, pushed the box off the screen or under the toasts (at 1400×900, 1100×600, 844×390 and 390×844); once
  it's drawn, and as a fourth toast takes the first's place, the box is brought back into view clear of them.
  Download PDF was disabled while the PDF was made, dropping focus to the page, then and after, and when it failed;
  focus stays on it, a second press doing nothing, its line saying when it's downloaded or why not. A share link's
  Blood pressure and Body temperature at home said "each reading taken at home with a phone app" over a page listing
  readings typed in; they say "sent by a phone app or typed in", and the Journal names the symptom group an entry was
  logged with, which its page shows.
- **Records in: lab-name matches to check no longer applied by a review left waiting, and Keep, the upgrade and a
  review's choice treating them rightly** (#575): a review read before a match became one to check (as at the upgrade)
  still said "Matched as before" and, added, filed the results under the look-alike; read again or added, its matches
  are checked again, and one to check is a "Maybe", not applied. Keep in Admin, Lab name matches confirms only the
  match it showed: once another admin has changed it, Keep is refused, saying what it is now, rather than putting the
  look-alike back, and Install activity says it was kept ("kept the lab name match for “X” → “Y”"), not changed from
  “Y” to “Y”. The upgrade no longer marks a match an admin had changed as to check. And a review's choice for a name
  whose match is to check is remembered in its place, as the review says.
- **Records in: a lab-name match an admin forgets or changes no longer applied by a review left waiting** (#583): a
  review read before an admin's Forget or Change of a match it applied still filed the results under the old series
  when added; added, each match is checked against Admin, Lab name matches as they are now, and one forgotten or
  changed since isn't applied (the results keep their own name) or counted as used. Any change to the matches (a
  choice remembered, kept, changed or forgotten) has a waiting review planned again when it's read, so it shows the
  match as it is now. A name whose match is to check no longer says a choice from the list is "this time" only: it's
  used for later imports too.
- **Share links: each section's line names what its page shows, and Procedures sends only that** (#576): the line on
  the share form (and the link's page) for each section is the owner's account of what a holder sees, and several left
  things out: Costs' Service column naming the care, a hospital stay's nights, admission type and reason, each
  medication's status and that one started before the link's dates is listed, Immunizations' "by whom", the results'
  panel, names and trend, the journal's severity and mood. Each line now names every column and detail its page shows.
  Procedures, whose page shows a date, kind and title, was also sent each one's clinician, status and hospital; it's
  sent only those three. A server test ties each section's sent fields to the words of its line.
- **Share links: each section's line says what its columns hold, a reading's device and app among them** (#581): the
  lines named each column but not all it can hold. Blood pressure's, temperature's and blood oxygen's now say each
  reading's device and app (or "Typed in"), blood oxygen's that readings a device sent one at a time are listed with
  their time; ECGs' the device that made each one; the medication log's a phone dose's app and the dose taken;
  glucose's each day's count of readings and a CGM's hours worn. Visits' names a transfer to or from another hospital
  and a stay found from inpatient results' last result; Costs' says the service or medicine a claim was for (a
  pharmacy claim's is the medicine). A server test checks each kind of content against its line on a profile with a
  device, an app, a transfer and a pharmacy claim, and that every measure's line says where its readings came from.
- **Ids that come back: a deleted profile's phone data no longer in the next profile, a stale page no longer editing
  another record, and a sign-in after a sign-out logged** (#588): the newest row's id, once deleted, went to the next
  row made. A profile made after deleting the newest one got its id, and so its watch receiver slot: once its phone
  was set up it showed the deleted person's readings, and its uploads merged into them. A page loaded before an undo
  hid, renamed or merged the record the next import brought; a stale page's save or delete of a journal entry, dose,
  reminder or edit changed the one made after it; and the next sign-in after the newest session signed out had its
  views and document opens taken as logged already. Ids are never given again now (schema version 39 makes those
  tables again, every row and key kept, each count after the highest id it has had), so a stale page's change is
  refused; a deleted profile's slot is deleted by the receiver (Delete this profile says so), and a new profile skips
  any id a slot was left on disk for; and a view is logged once per session and account.
- **Export everything: a move to another Sanguity keeps the records, corrections, journal and medication log, and
  only an owner's export has the activity log** (#589): the export held the records with the corrections already
  applied, so hidden and merged-in records were gone and renamed titles baked in, and loading it dropped the
  corrections, same-result decisions, the journal and its photos, the medication log and reminders. It now holds the
  records as imported, with the corrections, same-result decisions and Costs marks beside them, and loading it (by
  upload on the import page, whose review says what comes back, or `server.manage import`) puts all of them back,
  each correction still undoable there; a damaged one is refused whole. The activity log, owners' only on the page,
  was in an editor's export too, share-link viewers' addresses included; it's in an owner's only. The Sharing page
  and the zip's README say what doesn't come back (the activity log, sharing, share links, calendar feeds, connected
  sources, which import each record came from).
- **What outlived it: the offline copy after access ends, a cancelled review's samples, a deleted profile's lab-name
  matches, abandoned journal photos, and a pull's store after Disconnect** (#591): a device's offline copy of a
  profile stayed readable after its owner removed the person, or they left it, until the sign-in ended; it goes as soon
  as a page hears the profile isn't theirs, and on Leave or Delete. An import cancelled at its review (or one that
  failed) kept the sample records, lab names and matches the review showed, readable by any editor; it keeps only its
  counts, and older ones lose the rest when the app starts. Deleting a profile left the lab-name matches its reviews
  made listed on Admin and applied to every profile; they go with it, unless another profile's import has used one
  since or an admin kept or changed it, and the delete dialog says so. A photo sent for a journal entry never saved
  stayed until another photo was sent to that profile; abandoned ones also go when the app starts, and a photo's file
  is removed only once the change dropping it is saved. A pull still reading when its source was disconnected wrote
  what it read into the connection's store afterwards; the store is written only while the connection is active,
  and Disconnect with its records removed also cancels a first pull waiting for its review.
- **The watch receiver: phone data of profiles deleted before #588, and what a restore replaced, no longer kept for
  good** (#593): a profile deleted before #588 left its receiver slot (database, uploads, summary, ECG samples) on disk,
  unreachable, and in every backup; a restore's `before-restore-<time>/` folder, which can hold a profile deleted
  since, was never deleted; and an upload checked just before its profile was deleted could be written after, which
  the first profile's slot kept. The app now tells the receiver every slot a profile reads; a slot none reads and no
  secret uploads to is deleted a week after the receiver first finds it so (`SLOT_GRACE_DAYS`), a restore's folder 30
  days after the restore (`RESTORE_KEEP_DAYS`), at start and hourly; an upload whose secret goes while it's being
  written is taken out and refused, and one queued isn't folded in. README and docs/database.md say what the receiver
  keeps and for how long.
- **Access: an admin into a profile's records only after the fresh check, two-factor sign-in turned on and a passkey
  removed only with the password, and share links and calendar feeds that stay ended** (#590): disabling a profile's
  only owner, giving a profile without an owner a new one (yourself or anyone else) and removing an account while
  handing its profiles over now ask for the fresh check (the password, a code or a passkey within a few minutes), as
  resetting a password does: an admin session left open could otherwise reach anyone's records. Turning on two-factor
  sign-in asks for your password first, so a device left signed in can't turn on an app of its own and lock you out;
  removing a passkey asks for it too, and signs out every other device. A share link stopped because its maker is no
  longer an owner (removed, made an editor or viewer, disabled, removed for good) is revoked for good, and no longer
  opens again when they're an owner again; a calendar feed is deleted when its person loses access to the profile
  (it answered again, unlisted, once they were added back), and on Sign out all other devices, an admin's reset of
  their password or two-factor sign-in, and a sign-in with a recovery code, each of which may follow a lost phone.
  Links and feeds an older version left to come back are ended when the app starts.
- **Races: a backup missing a file its own database lists, the same record saved twice at once, a Disconnect during
  a first pull, the receiver's tracebacks and the TrueNAS app's small /tmp** (#592): a file removed while a backup
  read the files (a journal photo deleted, an upload removed) was left out, though the backup's database still listed
  it, and Check a backup said it was fine. The database is now snapshotted first and taken again after any such
  removal, and Check reports any journal photo, uploaded file or document its database names that isn't in it. The
  same records typed in from two tabs at once, or saved by an import and a sync together, were each checked for
  duplicates before either was saved, and both saved; the check is made under the write lock in all three, and the
  typed-in save found different there is refused, saying why, with nothing saved. A Disconnect at any point of a first
  pull (as its job was made, queued, read, waiting for its review, being saved, or the review confirmed afterwards)
  could leave its review waiting or save its records to the disconnected source; it cancels the first pull whether its
  records are kept or not, and the Disconnect form says so. The watch receiver no longer logs tracebacks or an error's
  message, which could quote an upload's values. In the TrueNAS app, the app's `/tmp`, where an import reads its upload
  decrypted, was 64 MiB; it's half the app's memory limit, an upload that won't fit is refused saying how much room it
  needs, and nginx no longer spills large answers (an export) to its temporary files.
- **What a restore replaced no longer kept for good by the app** (#595): a restore moved the data it replaced to
  `DATA_DIR/before-restore-<time>/` and never deleted it, so a profile deleted before the restore, or since, stayed
  there. The app deletes it 30 days after the restore (`RESTORE_KEEP_DAYS`), at start and hourly, each deletion in the
  install's activity log; **Admin → Backups** says so under Restore, lists each one with when it goes, and has a
  **Delete now** (asked first, with the fresh check). No backup includes it, which a server test now holds to.
- **A deleted profile leaves no folder behind** (#932): deleting a profile moved its folder to
  `profiles/.deleting-<id>/` before it had the write lock and removed that once the deletion was saved. Stopped in
  between, the folder stayed for good, in every backup; a pull or an import saving at that moment wrote a new
  `profiles/<id>/` that outlived the deletion; and a deletion that then failed couldn't move the folder back onto it,
  leaving the profile's photos and uploads stranded. The folder is now moved aside only under the write lock, so what
  a save wrote goes with it, and whatever was written to the profile's folder meanwhile goes once the deletion is
  saved; a failure puts it back beside anything new, never onto it; and at start the app puts back a live profile's
  folder a stop left aside and removes a deleted one's, and any `profiles/<id>/` no profile owns.
- **A file attached to a record typed in that's never saved no longer kept for good** (#933): the page sends the
  file as an upload at once, and an upload no import read was kept, listed nowhere, yet in **Export everything** and
  every backup. One no record holds is now removed at the first start a day on, as an upload left unfinished is, and
  so is an upload whose import was never started; a saved record's file, and an export's uploads put back with
  `server.manage import`, are kept.
- **Undoing an import made with `server.manage import` deletes what it was loaded from** (#934): an export loaded
  with it was unpacked into the profile's folder (`imported/`: its `data.json` with every record, its documents and
  watch data) and a profile's records from before schema version 10 were kept as `data-before-v10.json`; undoing the
  import removed its records but neither file, which stayed in every backup. Undoing it now deletes the unpacked export,
  its watch data no longer shown (an upload's kept), and the history entry says so; the records file from before
  version 10 is deleted once it's loaded, and one an earlier version kept is deleted at the next start; so is a
  profile's `settings.json` from before schema version 18, kept as `settings-before-v18.json` until now.
- **A backup's manifest no longer says whose profile tracks their cycle, and the data is readable only by the app's
  user** (#935): a backup's plain `manifest.json` counted each profile's phone database's rows by table name
  (`"cycle": 37`, a dose log's), readable without the key; a profile's cycle tracking setting stayed in the database,
  and its backups, after tracking was turned off; and the database and its WAL were 0644 and the data folders 0755,
  readable by other users on the host. The row counts are now sealed with the data key (a check reads them, and a
  backup's from before as they are); the setting goes once its deletion is done; and the app makes what it keeps with
  umask 077 (database 0600, folders 0700), an older install's made so at its first start.
- **The phone and watch data a restore leaves to be moved in by hand is listed, and deleted 30 days on** (#603, the
  owner's decision): where the receiver's keys folder can't be written, a restore leaves the backup's phone and watch
  data in `DATA_DIR/watch-restored-<time>/`, which nothing deleted or listed, though it can hold a profile deleted
  since. **Admin → Backups** now lists it beside what restores replaced, said as the phone and watch data to move in,
  deletes it 30 days after the restore (`RESTORE_KEEP_DAYS`) at start and hourly, logged, and has a **Delete now**;
  the restore says so. A second such restore in the same second leaves its own folder rather than failing.
- **A restore brings back records only, keeping today's access** (#917, the owner's decision): a restore put the
  backup's database back whole, so every access ended since it was made came back with it: a revoked share link, a
  calendar feed, a removed member, an old session and a replaced password all worked again, and nothing said so. Now
  accounts and their passwords, passkeys and two-factor sign-in, who may see each profile, share links, calendar
  feeds, phone upload secrets and connected sources' sign-ins stay as they are, taken from the database being replaced,
  and everyone is signed out (a source disconnected since stays so, its refresh token and what it read not brought
  back; one still connected pulls again what it brought since; one connected since is kept, to pull from the start);
  a profile deleted since comes back with nobody given access (an admin gives it an owner) and one made since isn't in
  the backup, and the restore names both. With no database to replace (a new machine), or another install's, all of it
  comes from the backup as it was then, and the restore says so and what to check. README's Backup and restore says so.
- **A connected source's address can't move while a profile is connected to it** (#926): an admin could change a
  source's FHIR base while profiles were connected; once tested at the new address, a Disconnect sent the
  connection's refresh token to that server's revocation endpoint, which then held the patient's portal access, and
  the connection's pulls stopped. The address now can't change while any profile is connected to the source, as it
  can't be removed then (the admin is told to add the new address as another source, or disconnect them first); a
  sign-in started at the old address is used up by the change; and a connection whose source was moved before is
  contacted only at its own address, its Disconnect sending its tokens nowhere else (the page says to end access in
  the portal).
- **A review's lab-name match is its profile's own, and only a series it offered** (#927): a lab name matched at an
  import's review was remembered for the whole install and applied, without asking, to every other profile's uploads,
  pulls and results typed in ("Matched as before"), and any text sent was taken as the series: an editor of their own
  new profile filed another account's results under a name of their choosing. Now a review's choice applies to that
  profile's later imports only, and must be a series the review offered or a test Sanguity's list knows (anything
  else is refused, with nothing saved). A match an admin made or changed before applies to every profile, as it did;
  Admin → Lab name matches says which are for one profile. At the upgrade (schema version 41) each match a review made
  becomes its import's profile's; one whose import is gone stays for every profile but is to check, unless it's the
  same name written another way.
- **Authenticator codes stop after 100 wrong ones in a row** (#928): the sign-in throttle forgets after 15 minutes,
  and a ticket's five wrong codes cost only the password again, so someone who knew a password could try about 2,200
  codes a day from new addresses: a 0.7% chance a day of getting in, 91% in a year. Wrong codes are now counted per
  account since its last right one (schema version 42), at sign-in, the fresh check and new recovery codes alike; at
  100 the account's codes stop working, a right one too, until a recovery code is used or an admin resets two-factor
  sign-in. The sign-in and Account pages tell the person (a recovery code or a passkey still signs them in), and admins
  see it on Admin, beside the account in Accounts and in the install's activity log.
- **A phone upload secret goes with its maker's access** (#929): removing someone from a profile, making them a
  viewer or disabling their account ended their share links and calendar feeds (#590), but the phone upload secret
  they had made stayed, so their phone kept writing readings into the profile (a removed editor's 95.5 kg was taken).
  Now the secret goes, for good, when its maker can no longer change the profile, and the receiver stops taking it;
  the profile's activity log says so, Sharing's Remove, Leave and a change to viewer say it first, and someone who
  can change the profile makes a new one under Sources → Phone and watch. A secret an older version left behind this
  way goes when the app starts.
- **The fresh check with a passkey verifies the person** (#930): it asked a passkey for user verification only if it
  could, and took an answer without it, so a security key left plugged into a computer left signed in passed the
  check before an admin's most powerful actions with a touch. It now asks for and requires the passkey's PIN,
  fingerprint or face, saying so if the passkey didn't check, and only a challenge made for the fresh check is taken
  (not one made for signing in).
- **A signed-in session's password checks have a limit per account, and admins see them** (#931): the fresh check,
  a password change and the password asked before a change to how someone signs in were throttled only per account
  and address, so a session left signed in could guess its person's password from many addresses: 60 wrong ones
  from 12, never slowed, and the admins' notice said nothing. They now share a per-account limit as sign-in has (30
  free tries, from any address, then waits), and each wrong password or code is in the admins' notice of failed
  sign-ins, which says how many came from a device already signed in and that resetting its password signs it out.
- **A restore over a damaged database goes ahead** (#958): keeping today's access (#917) read the database being
  replaced, and when it was damaged (not a database, or its pages overwritten), the reason many restores are made, the
  restore stopped with "file is not a database", after it had already left the phone and watch data to be moved in
  by hand. Now a database that can't be read is taken as none: the restore goes ahead with the backup's access, says
  so, and keeps the damaged file with what it replaced; and the phone data is handed over only once the restore will
  go ahead, so one that fails leaves none of it.
- **A backup made without the encryption key is written, and says what it lacks** (#959): since #935 sealed a
  backup's row counts with the key, `server.manage backup` run where the key file can't be read (a cron job without
  it mounted) ended in a raw error and wrote nothing. It now writes the backup, its files as they are, without the row
  counts, and says so and how to fix it; **Check a backup** says the counts weren't written and can't be compared.
- **An undo no longer hides the watch data of an import saved at the same moment** (#938): once an undo had committed,
  it rebuilt the merged watch file without the write lock, so an import saving its watch data meanwhile (its summary
  written, its import not yet committed) had the merged file written over without its days, which stayed hidden until
  the next rebuild. The rebuild now waits for the write lock, as the import holds it until it's saved.
- **A file half written when the app stopped is removed from its upload at the next start** (#940): an uploaded
  Apple Health export written again without its cycle records (#555), or a file still arriving, is written sealed
  beside its upload's files and then takes its name; a stop in between left that copy in the upload's folder for
  good, and in every backup. The start's tidying of uploads removes it.
- **A file attached to a record typed in and never saved goes a day on, though its account was removed** (#944): #933
  keeps an export's uploads put back with `server.manage import`, which no account made, and took any upload made
  by none for one of them, so a file whose account was removed within the day was kept for good. An upload put back
  from an export now says so (schema version 43), and every other one no import read and no record holds goes at the
  first start a day on. Ones from before that no account made and no import read are kept, as they may be an export's.
- **Each export loaded with `server.manage import` keeps its own folder, deleted with its import** (#945): an export
  was unpacked into the profile's `imported/`, which a later export loaded emptied before its own import was saved (one
  that then failed left the earlier records' documents without their files), and a folder loaded later left the
  earlier export there, its `data.json` holding every record, until that later import was undone. Now each is unpacked
  into a folder of its import's own: once a later import replacing its records is saved, it goes (and the watch data
  in it is no longer shown), one that fails leaves it as it was, undoing it deletes it, and what a stop leaves goes at
  the next start. An export loaded again keeps its documents' ids. What an older version unpacked into `imported/`
  itself goes with the next import that replaces it.
- **An export loaded with `server.manage import` before #918 loses its activity log at the next start** (#948): #918
  stopped the command line keeping an export's activity log (who opened the old profile, from where; owners only
  there) and cycle records in the profile's `imported/`, but one loaded before still held them, in every backup. The
  start's sweep removes them, and nothing else of what it was loaded from.
- **The watch receiver keeps nothing saying cycle tracking was on, once the app has seen its deletion done** (#946):
  after tracking was turned off, the receiver's `cycle.json` kept `{"on": false, "purged": …}` in its data folder for
  good, and its database the deletion's note, though the app had let go of its own record of it (#935). Both go once
  the app no longer asks for that deletion.
- **Export as FHIR holds one result from several sources once, as the page shows it** (#947): a Potassium 5.2 in a
  portal's report, a hospital's report of the same draw and a spreadsheet, not linked as the same result, is one result
  in Labs, the visit summary and share links (#825), but went into the bundle three times. It's one Observation now,
  in each report that holds it.
- **Another portal's FHIR records with the same ids are added as their own** (#967): a FHIR record's key is its plain
  id unless one upload mixes servers, so clinic B's export after hospital A's, with the same ids, had clinic B's
  Lisinopril and Hypertension left out as already here (since #955 no longer put in place of hospital A's). Now a
  record whose id a record of another server holds is added beside it, its key naming its server; clinic B's file
  again is already here, its newer one updates clinic B's records, never hospital A's. A record saved before #955,
  which doesn't say its server, is taken for the same record, as before.
- **Two clinics' C-CDA or CareSpace records with the same ids are each their own** (#968): for importers other than
  FHIR, a record's source was taken to be its importer (#955), so a second clinic's C-CDA whose medication had the
  first's id (one root and extension) was put in the first one's place, and a second clinic's CareSpace export lost
  its documents of the same file names as already here. Each now says its source where the file says it (a C-CDA's
  custodian, a CareSpace export's clinic): the other clinic's is added as its own, and a record is updated only from
  its own clinic.
- **A lab report hidden by hand is no longer counted on its draw's badge, and Hide says its results stay in Labs**
  (#950): hiding one of a draw's reports left it out of the draw's drawer, but its results were still counted on the
  draw's Timeline badge (12 against the drawer's 7), and a draw whose only report was hidden stayed, empty. Now a
  hidden report's results are on no lab draw, still in Labs, its charts, share links and the visit summary; a draw
  whose every report is hidden is hidden too, and hiding a draw hides its reports. The ⋯ menu's item for a draw or a
  report reads "Hide (results stay in Labs)", and the edit says so.
- **A deleted profile's saved page state leaves the browser with it** (#936): deleting a profile removed only this
  browser's note of the last profile picked; its records page view (the lab names picked on Labs among it) and Body
  and activity's options stayed until sign-out, there and in other members' browsers. They go on its Delete, and in
  any browser as soon as a page loads and the profile is no longer among the person's.
- **A reminder's only time says why it can't be removed** (#837): with one time left in a reminder's form, its
  Remove did nothing and said nothing. It's now shown as off, with "A reminder needs a time" as its tip and its
  description, and pressing it says so; the time stays.
- **The browser check keeps that tip off the reminder form's controls** (#977, `tests/browser_check.py`): a review
  had it opening below Remove, over Add another time. It opens above, over the form's "Times of day" or the drawer's
  subtitle, at every width and text size tried, by the keyboard and the mouse, and the check now holds it there.
- **On a phone, tapping a control that's off shows why beside it** (#986): the reason for the reminder's greyed
  Remove showed only on hover or keyboard focus, so a tap said it only in the form's status line, below the window
  on a phone with larger text. A tap on any control that's off with a reason (the reminder's Remove, a button that
  needs the server while offline) now shows its reason beside it, as hovering does, until the next tap.
- **Adding a reminder's time is said** (#867): after Remove time, "Time 2 removed; 1 time left" stayed at the
  form's foot once Add another time had made it two. Adding a time now says "Time 2 added" there instead.
- **A period's button keeps focus as the fonts arrive** (#747): the presets' row is fitted again once the app's
  fonts have loaded (#656), and a preset or Since button that had focus then lost it to the page, once per page
  load. That redraw keeps focus too, or gives it to More… where the button has gone in there.
- **A menu's tick is clear of its words with larger text** (#746): a picked item's ✓ in the period's sheet, More…
  and the profile menu grows with the text, but the room for it didn't, so at 200% it covered the item's first
  letter ("✓Last 2 years"). The room now grows with the text too; at the usual size nothing moves.
- **On a phone, what Tab brings into view clears the tab bar, ring and all** (#767): the page kept focus clear of
  the tab bar by exactly the bar's height, so a focus ring's bottom edge was under the bar, on every tab. It now
  leaves 8 px more, as it does under the top bar.
- **The Timeline's month heading no longer covers the row Shift+Tab reaches, with larger text** (#739): a row given
  focus was scrolled a fixed 44 px clear of the month heading stuck above it, but at 200% text the heading is 62 px
  tall, so the row's top and its focus ring were under it. The room now grows with the heading's text.
- **A Timeline row's focus ring shows whole beside a month's heading** (#976): a month's first row given focus had the
  top of its ring under its heading, even where the heading wasn't stuck, its last row had the ring's foot under the
  next month's heading, and on a phone the ring's right side was cut at the list's edge. The ring is now drawn just
  inside the row, whole wherever the row is.
- **Turning a phone keeps what has focus in sight** (#738): from upright to sideways and back, the page kept focus on
  a chart, a button or a Timeline row but left it out of sight, a row thousands of pixels away. What has focus and
  was in sight before the turn is brought back into sight after it.
- **A record's results fit a narrow drawer, the flag beside the value** (#829): on a phone with larger text, or at
  320 px, the drawer's results table scrolled sideways with its flag ("▼ Low") off to the right, only the red value
  showing. Where its four columns don't fit, each result is now a few lines: the test, its value with the flag beside
  it, and its reference range. A screen reader still reads it as a table; wider drawers are as before.
- **…and each of those results is four cells to a screen reader** (#988): laid out as lines, a result with no flag
  dropped its empty Flag cell, so a screen reader heard three cells in that row and four in a flagged one. The empty
  cell is now only hidden from sight, and every row keeps its four cells.
- **Medication names are whole on the Timeline and the Medications tab** (#643): a medication's name in the
  Timeline's gutter and beside the Medications tab's lane was cut to fit ("Acyclo…" at 200% text on a phone, and
  shortened at the usual size too), the whole name only in a tooltip a touch screen can't show. Each name is now
  whole: on as many lines as it needs beside its row, or over its row where a word of it doesn't fit beside it.
- **Medication names are whole on Labs' event track too** (#978): with Medications ticked on Labs, each name over its
  row was cut to the charts' width and to 40 letters ("Amoxicillin 875 mg…" at 200% text on a phone), its whole name
  nowhere a touch screen could reach. Each name is now whole, on as many lines as it needs over its row.
- **Date and time fields show their whole date with larger text** (#797): Settings → Milestones' date column, the
  period's custom dates on a phone and Type records in's date and time cut their year with larger text ("04/14/20",
  "03/14/2"), and Type records in's time was cut on a wide screen too ("10:45 AN"). Each is now at least as wide as
  its date or time: the column grows, the second date goes on a line of its own, or the date and the time each take
  a line on a narrow phone.
- **Merging two lab reports by hand keeps both reports' results** (#972): merging one lab event into another (results
  typed in, merged into the portal's report of that day or the day before) kept only the first one's rows, so the
  merged-in results had no row in the drawer, and their own lab day listed the portal's report a second time. Now
  the merged report lists both's results, each with its flag, the lab day is titled for all of them and its badge
  counts what its drawer shows, a lab day left with nothing goes, Export as FHIR sends each result once, and undoing
  the merge puts both back.
- **A medication renamed by its source keeps its reminders and doses** (#960): a portal's next export, or a connected
  source's next pull, naming a medication another way (Lisinopril, then Prinivil) updated it in place, but its
  reminders, its logged doses and the side effects linked to it stayed with the old name, a medication no longer
  there: the reminder dropped out of the calendar feed and the doses out of its log. Now they go with it, as they do
  when you rename it yourself, and undoing that import puts them back. A medication you renamed keeps your name.
- **A restore keeps each profile's cycle tracking as it is today** (#964): cycle tracking turned off after a backup was
  made came back on when the backup was restored, its cycle records with it. As a restore keeps today's access
  (#917), it now keeps each profile's tracking on or off as it is, and where it's off now, or the cycle records were
  deleted after the backup, the backup's aren't brought back (an uploaded export's, and those in an Apple Health
  export uploaded; the watch receiver deletes its copy when it starts). The restore says so, naming no profile.
- **Another server's lab result with the same ids is never put in place of this one's** (#970): a lab result is
  updated in place when its source sends it again amended (#869), but the record was found by its own id alone, so
  clinic B's FHIR export with hospital A's Observation and report ids (or a second clinic's C-CDA with the same
  organizer id) was taken for A's sent again: B's range and flag replaced A's, a High gone. Now each lab report says
  its source (its server, a C-CDA's custodian), and a result is updated only from its own: B's is kept as a copy with
  its own row, and A's file again updates A's alone.
- **A connected source's pull never changes another server's records with the same ids** (#971): with hospital A's
  FHIR export uploaded first, a later pull from a connected portal whose records have the same plain ids changed A's:
  the portal's Atorvastatin, stopped, was put in place of A's Metformin, and its Hyperlipidemia, resolved, in place of
  A's diabetes, while the portal's own records stayed as they were. Now a pull updates only its own source's records:
  the portal's are changed, A's stay as they are, and Undo puts the portal's back. What a connection saved before,
  which doesn't say its source, is still its own (#1021), so a source that names itself another way than its address
  still has its results and records updated in place, never added again beside them.
- **A reminder's From and Until keep their year with larger text** (#987): on a phone at 200% text the reminder
  form's dates were cut ("11/25/202", "mm/dd/yy"), and so were a dose's and a journal entry's date and time, which
  share that row. Each is now at least as wide as its date or time, the second on a line of its own where both don't
  fit; a reminder's time does the same beside its Remove at 320 px. At the usual size they're side by side as before.
- **Labs → Latest: every lab's most recent result in one list** (#993): to see where each lab stood, you opened its
  chart, one at a time. Labs has a fourth view beside Chart, Heatmap and Compare, **Latest** (`#labs-latest`): a row
  for each lab with a result in the period, its latest value and unit as Labs shows it, its ▲, ▼ or ◆ with its word,
  its range and its day, both of two results at that time; how many labs have none in the period is said. A row opens
  its lab's chart, and Back returns to the row. It reads each result as Chart, the heatmap, the Overview and the
  summary do.
- **Latest grouped by panel, with Flagged only and a name filter** (#994): Latest's rows are under their panels, as
  every list of labs is, Other last; **Flagged only** and a name filter narrow them, the heading saying how many
  ("3 of 12 labs, flagged only"), and both are kept for the profile in this browser. A lab whose report named no
  panel (typed in, or from a spreadsheet) now takes the panel another report gave the same lab, else the one
  `lab-aliases.json`'s new `panels` table names (blood count, metabolic, liver, …), everywhere labs are grouped,
  where it was under Other. A name typed in the filter goes at sign-out, as the labs picked on Labs do, and the
  filters go with the profile when it's deleted or no longer yours.
- **Latest says each result's change since the one before, and how long ago it was taken** (#995): each row gives
  the change from the lab's result before ("↑ 0.4", "↓ 12", "no change", "–" for its only one), in its unit, as
  the key-lab tiles say it, and "12 days ago" by your own time zone. Two results at the latest time each have their
  change from the result before them. A result a year or more old is dimmed, still easy to read, and says "last
  taken 2 years ago".
- **Latest marks what's new** (#996): after an upload, a sync or results typed in, nothing showed which results
  were new. Results added since this browser last showed Latest for the profile are marked **New** ("New · today",
  when they came), with a count in the heading; the marks go the next time the page is loaded. What was last shown
  is kept in this browser for each profile and never sent anywhere; with the browser's storage blocked, nothing is
  marked.
- **Labs opens on Latest on a phone** (#997): on a phone Labs' charts are harder to read than a list. At phone widths
  Labs now opens on Latest, wider screens on Chart as before; Chart, Heatmap and Compare are a tap away. Once you
  pick a view, Labs opens there, from the tab bar on any page and after a reload, for that profile.
- **Each of Labs' views has its own address** (#1026): `#labs` was both the charts' address and where Labs opens, so
  a chart opened from Latest, a key-lab tile, a lab's panel or the command palette came back as Latest or the view
  you picked when the page reloaded, and Type them in's **See them on Labs** didn't chart the labs typed. The charts
  are now at `#labs-chart`, beside `#labs-heatmap`, `#labs-compare` and `#labs-latest`, and `#labs` alone opens Labs
  where it opens; a reload, Back and Forward and a row opened in a new tab each land on the same view.
- **Latest's New marks what it hasn't shown you yet, and its rough edges** (#1027): a result was taken as seen as soon
  as Latest was drawn, even outside the period, hidden by Flagged only, below the fold or passed on the way to a chart,
  so it was never marked. A result is now marked New until its row has been on screen, and the count is in the
  heading. Back returns to the row you opened only from that chart, and again after Forward (which focuses the
  chart); a long unit no longer runs past the card at 320 px with larger text; two results at one time with no
  range say so once, and a period with no results says so in one line.
- **A server that stamps each write's source is one source** (#1022): a FHIR server that marks each record it saves
  with that write's request (HAPI FHIR's `meta.source` "#<request id>") had its records taken for many servers': at
  the next pull, a medication it stopped, a problem it resolved and a result it amended were each added as a copy
  beside the old one, the result with no row in the drawer. A server is now named by the part of its `meta.source`
  that stays the same (before any "#", else its address), so each is updated in place.
- **Merge with… offers only what can be merged** (#1023): it listed every event within a week, so a lab result could
  be merged into a lab draw or a visit, or a lab draw into a lab result, leaving results with no row in any drawer,
  reports listed by no lab draw, or a draw's count of results against what its drawer showed. Now a lab draw is offered
  only the lab draws near it, a lab result only the lab results, and anything else neither; the server refuses the
  rest, and such a merge made before isn't applied (it's still listed under All edits, to undo).
- **Every lab result is within All** (#841): the records' period reached only their events and the watch's days, so a
  profile holding lab results and no events didn't open ("Invalid time value"), and a result before the first event
  or after the last (a lab draw hidden by hand, results with no lab event) was past All's ends and shown nowhere on
  Labs. The period now reaches every result: such a profile opens, and All shows each one.
- **No page scrolls sideways on a 320 px phone with larger text** (#1012): at 200% text the Overview's upcoming
  appointments and Costs' groups ran past the screen's edge, taking the tab bar's More with them, and so did a target's
  fields on Settings, your devices on Account (from 150%) and the getting-started guide's steps, whose names ran over
  each other too. A row's date or amount now goes under its name where both don't fit, a device's dates a line each,
  and the guide's steps are a list; at the usual size nothing moves.
- **Labs' result dots have rims in the system's colours in forced colours** (#1013): against a contrast theme opposite
  to the app's, each result's dot and ▲ or ▼ kept the app's card colour as its rim, and Compare its marks' rims and its
  rings' hollows, as Body's did before #975. A mark's rim or hollow is the system's background now, on every chart.
- **Glucose's "Below 54" and "Above 180" shares are told apart in forced colours** (#1014): both were close to the
  system's text colour there, at the time-in-ranges bar's two ends and in its key. The over-180 share and its key are
  hatched in forced colours now; elsewhere they look as before.
- **A journal entry's Kind and a dose's What happened show every option with larger text** (#1024): on a phone their
  last options ("Side effect" and "Mood", "Skipped") were cut, the switch scrolling sideways with no scrollbar to say
  so. Where they don't fit on one line they now wrap onto a second; at the usual size they're as before.
- **CI's browser check runs in three parts at once, beside the other tests** (#1029, `tests/browser_check.py`,
  `.github/workflows/check.yml`): it took about 63 of the check job's 75 minutes, one check after another, and said
  nothing until it ended. It now prints each check as it's made, with its time, and ends with the slowest checks and
  each section's time; #900's 1 px and #894's 4 px sweeps check a fixed sample of their widths (the edges, each side
  of the breakpoints, and the widths each issue found broken), every width with `BROWSER_CHECK_FULL=1`, which CI
  sets nightly, on demand and on a release; and CI runs it as three jobs (`--part`), each with its own app. Run
  without `--part`, it still does everything in one.
- **Records saved before #1022 from a server that stamps each write are found again** (#1032): they were saved under
  keys naming the write's stamp, so each would still be added as a copy the next time it changed at its source. At the
  first start after the upgrade they're keyed by the server itself, with their corrections, and updated in place.
- **The charts' hover ring is in the system's colours in forced colours** (#1035): on Labs, Compare and a lab's panel
  the ring round the point under the pointer kept the app's ink, a light ring on the system's white with the app dark.
  It's the system's text colour there now; elsewhere it looks as before.
- **The other marks drawn in the app's ink are in the system's colours in forced colours** (#1038): against a contrast
  theme opposite to the app's, the ring round a chosen event, journal entry, mood or cycle day, a medication's span,
  its ring, change, stop, open end, fills and supply line, the doses and the body map's outlines kept the app's ink or
  grey, 1.2:1 to 2.3:1 on the system's background. They're the system's text colour there now, 3:1 or more; the
  heatmap's marks, on cells in the app's colours, keep its ink, and elsewhere everything looks as before.
- **The marks the app colours grey from its scripts are in the system's colours in forced colours**
  (#1053): chart activity, immunizations, letters, the watch, ECGs and medications are drawn in the app's greys, and
  with a contrast theme opposite to the app's their dots were 1.8:1 to 2.3:1 on the system's background, the steps
  1.5:1, Costs' "Paid by insurance" bars and key 2.8:1, and Compare's second lab (its line, medians and keys) 1.8:1.
  Every grey the app gives a mark from its scripts is the system's text colour there now, set once where the colours
  are given; the heatmap's marks, on cells in the app's colours, keep its ink, and elsewhere they look as before.
- **A server setting is the environment's only when someone set it there** (#999): both compose files passed every
  setting with its default filled in (`SESSION_DAYS: ${SESSION_DAYS:-30}`), CasaOS and Unraid passed `auto` and an
  empty `PUBLIC_ORIGINS`, and TrueNAS always passed its Secure cookie field, so with the environment winning over
  what the app saves, every setting would have been fixed on every install. The compose files now pass each as
  `${NAME:-}` (empty unless `.env` sets it), every one of them, so `.env` can set any (ten weren't passed at all),
  and the templates pass a setting only when it's changed; `.env.example` has them all commented out. In the server
  one accessor, `config.setting(NAME)`, reads each where it's used: the environment's value when set, else the value
  saved in the app, else the default, so a change applies at once (the journal photo and attachment limits too). The
  server's list of its settings says which the environment sets, naming the variable, and a change to one is
  refused. `deploy/check.py` checks every template, and the docker job that an install with no `.env` sets none.
- **Every change to a server setting asks for the fresh check, the log has its old and new value, and the command
  line can put one back** (#1006): turning on two-factor sign-in for everyone and the Sync defaults were changed
  without the admin's fresh check, and the install's activity log named the setting but not what it was or became.
  Each change to an install setting, its reset and the two-factor rule now asks for it (the password, a code or a
  passkey within `REAUTH_MINUTES`), in the Sync defaults' card or above the switch, with focus back on the control
  after; a change that changes nothing doesn't. Its log entry has the old and new value ("from on to off"), a
  section's reset each setting's. `python -m server.manage config show` lists every server setting, its value and
  where it comes from, and `config reset SETTING` or `--all` takes away what was saved in the app, which the running
  app follows within seconds; `SANGUITY_SAVED_SETTINGS=off` in `.env` leaves everything saved in the app out until
  it's taken out again, the way back in when a saved value locks everyone out (README, The server's settings).
- **The phone upload address names the port TrueNAS, Unraid and CasaOS publish, and the host a proxy served** (#1007):
  those templates published the receiver's port but didn't tell the app, so the address on Sources → Phone and watch
  said 8731 whatever port was chosen; and with no public address it took the Host the request was sent on, where the
  calendar's and Find your provider's addresses take the host a reverse proxy says it served. TrueNAS passes its
  receiver port, CasaOS its fixed 8731, and Unraid has a second field for the same number (an Unraid template can't
  copy a port into a variable; change both together); the address takes X-Forwarded-Host as the others do.
- **The Sync defaults' help names a place that sets the attachment ceiling** (#1008): it said
  "SYNC_MAX_ATTACHMENT_MB in .env", which no compose file passed, so setting it there did nothing. Both compose files
  pass it now (#999), the help says where it's set on TrueNAS and Unraid too, and the ceiling is read at each use; a
  check keeps every variable a help or message sends someone to `.env` for one the compose files read.
- **Share links, calendar feed addresses and their QR codes are given at the public address where one is set**
  (#1009): the page made them from its own address, so a link made at the server's home-network address or a dev
  name couldn't be opened by the clinician it was sent to, though `PUBLIC_ORIGINS` names the address to give out.
  With one set, the server says it when it makes a link or a feed address (its first `https://` address, else its
  first, as connected sources' return address is taken), and the page makes the link, the address and the QR code
  from it; the link back in each calendar event takes the `https://` one too (it took the first by name, `http://`
  ones first). Without one, as before. The calendar's note about where a feed can be reached reads the address given.
- **One Settings page: This person, You, and Install for admins** (#991): settings were split across the top bar's two
  menus, with Account and Admin pages of their own. Settings is now one page, its sidebar in three named parts: **This
  person** (the profile's dashboard, About this person, labs and ranges, milestones, workouts, renaming or deleting
  it), **You** (sign-in and security, this device, display) and, for admins only, **Install** (an empty General for the
  server's own settings to come, then accounts, the install's activity, backups, connected-source apps, the provider
  directory, outside connections and lab name matches, with the admins' notices over them). Your menu has **Settings**,
  opening You, with "backups late" beside it for an admin; the profile menu has switching profiles, Sources, Sharing
  and New profile. The old addresses (`account.html`, `admin.html` and their sections, `settings.html#display`) open
  their part of Settings.
- **Install's cards are drawn on a slow device or connection too** (#1028): Admin's start asked Outside connections'
  script to draw once its own first answer came, and where that script hadn't loaded yet, it stopped there and the
  cards after it were never drawn. Settings → Install starts once all of its scripts are there.
- **Settings → Install → General: Host, the public addresses changed in the app** (#1000): `PUBLIC_ORIGINS` was set
  only in `.env` and needed a restart. An admin changes it here now, guarded: Save first says what the change does
  (the address given out, how many connected-source apps must register the new return address with their vendor, how
  many profiles' phones need the new upload address), then asks for it typed, then the fresh check; a list this page's
  own address wouldn't pass is refused, as the cross-site check would then refuse everything the page sends. It applies
  at once to the cross-site check, connected sources' return, the phone upload address, calendar links and Find your
  provider. Shown read-only beside it: the names passkeys were made at, what this page's request carried, the trusted
  proxies, the internal port and bind address, and the published web port, each with where it's set.
- **Settings → Install → General: Phone receiver, the upload address changed in the app** (#1003): `WATCH_UPLOAD_URL`, for
  a receiver behind your own reverse proxy, was set only in `.env`. An admin changes it here now; Save says first how
  many profiles' phones with an upload secret need the new address, and Sources → Phone and watch gives it at once.
  The receiver's own settings are shown read-only, each naming where it's set: its published port, time zone, how long
  phone data no profile names is kept, and how long what a restore replaced is kept.
- **New profile is offered only to who may create one** (#1001): with General → Security's "who may create profiles" at
  admins only, someone who isn't an admin no longer sees New profile in the profile menu or the palette, nor Create a
  profile in the notes for no profile; those say to ask an admin. The server still refuses one.
- **Phone receiver shows the receiver's time zone and how long unclaimed data is kept** (#998): compose, the release
  compose file, CasaOS and the all-in-one image give the app `TZ` and `SLOT_GRACE_DAYS` as they give the receiver
  (TrueNAS already did), so the rows say their values. The app's clock follows `TZ` then, as on TrueNAS and Unraid.
- **Settings → Install → General → Security** (#1001): requiring two-factor sign-in for everyone (moved from Accounts,
  which links to it), how long a sign-in lasts with and without a second factor, idle sign-out, who may create profiles
  (everyone, or admins only, which the server enforces), the shortest passwords, a one-time password's days, the
  fresh check's minutes and the sign-in throttle's free tries, each applying at once, bounded and never more lenient
  than the defaults; the Secure cookie and password checks at once shown read-only. A change that would end sign-ins
  says how many and asks first. You → Sign-in and security says how long a sign-in lasts.
- **General → Backups and logging** (#1002): the backups folder and the encryption key (its path and how many keys),
  each with what mounts it on this kind of install, and the schedule linking to Backups; how long activity is kept
  (`ACTIVITY_DAYS`), where fewer days asks first, with the count of entries it deletes to type; and where the app's
  output and its security log are read.
- **General → About, with the limits** (#1004): the version (a checkout says it has none) with a link to the releases
  page (nothing is contacted), the schema version, how it's deployed (`SANGUITY_DEPLOYMENT`, which every template now
  sets, `deploy/check.py` checks), who it runs as, the folders and configuration files with what mounts each, and the
  upload, connected-source and Health Link limits, read-only, each with its variable.
- **A restore keeps today's server settings** (#1005): it kept today's two-factor rule (#917) but brought back the
  backup's schedule, how many backups to keep, the sync defaults and General's settings. Every install-wide setting is
  today's now, as access is; with no database of this install's to keep them from, they're the backup's, named.
- **The provider directory's lists are added and updated from the page, not a command on the host** (#992): adding
  Epic's and Oracle Health's lists meant running `tools/build_directory.py` on the host (in Docker, a shell in the
  container), and again now and then. Settings → Install → Provider directory now has **Add the lists** (then
  **Update now**): after naming the two hosts it contacts and their terms, the server downloads them itself, in the
  background, through the outside-connections gateway (each contact in Outside connections and the install log),
  with its progress and outcome shown and said, and the next search uses them. **Keep them up to date** reads them
  weekly, off until an admin turns it on. A failed or cut-short download keeps the earlier list in use and says
  why. Find your provider gives an admin **Add them now**; the command line stays for servers that can't reach
  those hosts.
- **Key/value lists' labels no longer run over their values with larger text** (#1047): their label column was a fixed
  110 px (92 on phones), so at 200% text "Configuration", "Return address" or "Schedule" printed over the value beside
  it on General, Connected-source apps, Backups and records' drawers. The column now grows to its longest word, the
  value breaks long addresses, and where both don't fit the label sits above its value; as usual, nothing moves.
- **A server setting's change that must be confirmed is asked even while it doesn't apply yet** (#1042): with
  `SANGUITY_SAVED_SETTINGS=off`, fewer days of activity or a shorter sign-in was saved unasked and took effect once the
  flag was taken out, deleting activity or ending sign-ins nobody confirmed; a reset of a setting the environment sets
  likewise. Each is now asked from the value saved here, the one that applies then, and says when it takes effect.
- **The provider directory's weekly update is off while saved settings are left out** (#1043): with
  `SANGUITY_SAVED_SETTINGS=off` it read its saved switch all the same and went on contacting open.epic.com and
  raw.githubusercontent.com; it now reads the switch as every other setting is read, so recovery mode means off.
- **A record start-up can't key no longer stops the app starting** (#1044): #1032's re-keying of records saved
  before #1022 ran at every start-up with no guard, so one record it couldn't read stopped the app, every time. It
  goes record by record now: one it can't key is left as it was and named in the app's log and the install log, the
  rest are keyed, and it's tried again at the next start-up until none is left.
- **Connected-source apps says to set the public address in General → Host** (#1048): with none set, it still said to
  set PUBLIC_ORIGINS in .env and restart; it names Settings → Install → General → Host now (a link there), where it's
  set at once, and its example address breaks at 320 px with larger text instead of scrolling the page sideways.
- **Saving General's Host and Security together keeps focus in Host's confirmation** (#1049): the bar's Save opened
  Host's typed confirmation, then Security's save moved focus to its own heading, so the unconfirmed change was easy
  to miss. A save waiting on its confirmation keeps focus and its words in the bar; the others save after it and
  say so after them.
- **New profile waits for the server to say you may** (#1050): the profile menu showed it until the page had asked
  who's signed in, so with profiles admins only a member saw it briefly on a slow load; it's shown only once the
  answer says yes.
- **A restore that fails part-way puts today's data back** (#1055): one failing after today's files were moved
  aside (the disk filling while profiles are written, say) left the install empty; now what it wrote goes, today's
  files are moved back, and it says what happened and names the folder. Only what the restore wrote is removed: a
  folder being moved aside as it failed is left where it is, and if it couldn't all be put back the restore names just
  what to move back, never telling you to replace today's folder with a half copy.
- **`server.manage import` says what an upload it can't keep changed** (#1056): an upload past this server's limits
  is refused before anything is replaced; one failing after the records were replaced says they were imported, and
  the profile is no longer the setup build's, so a rebuild doesn't overwrite them.
- **The server refuses to remove an upload in use** (#1057): one holding a saved record's document, or one an
  import is reading or waiting in review on, is kept (409, saying why), not only when the page checks.
- **Copies of a changed record from before #1022 become one** (#1068): once #1032 had keyed them alike, a connected
  source's copies stayed doubled; at start-up each is one record saying what the latest pull says, with its
  corrections (undoing that pull puts back what the one before brought), and the app's log and Activity say how many.
- **Server settings fail closed when they can't be read** (#1046): a database busy or briefly missing gave the
  defaults for a moment (profiles for everyone among them); it keeps the values read before, and with none yet,
  Security's strictest permissions and limits (profiles admins only), signing no one out.
- **The log never holds an error's words, and a passkey step needs its ticket** (#1065): a setup build, settings.json,
  milestones or records that can't be loaded are logged where they failed, not with the error's words (which can quote
  a record); and a passkey step after a password is taken only with that password's ticket.
- **Idle sign-out ends a sign-in left open on a page that polls** (#1063): Phone and watch, a running import or
  backup, and the other checks a page makes on its own no longer count as use; Sessions leaves out sign-ins idle
  sign-out has ended.
- **Lab results doubled before #1022 become one too** (#1082): at the same start-up step, a connected source's copies
  of a lab result are one, row by row: the first pull's result and row saying what the latest says, in its lab day,
  with its corrections (undoing that pull puts back what the one before brought).
- **A date or time typed only partly stops the save** (#1073): "0830" with no AM or PM read as empty, so New
  reminder's extra time was dropped ("Reminder saved" with the other alone) and a journal entry saved with no time.
  No form saves while one of its date or time fields is half typed: it's marked, named in the message and focused.
- **Sign-out leaves no result's value in Latest's New marks** (#1070): what Latest has shown was kept in this
  browser as each result's import, time and value, and stayed after sign-out; it's kept by its place now (its
  import and which of that import's results it is), which says nothing of the result.
- **The records page's landmarks** (#1061): the not-medical-advice notice and the page's foot were two footer
  landmarks, now one; the period filters are a landmark of their own, "Period shown", and so is the line saying a
  connected source stopped syncing, when it shows.
- **Make the link says it's made** (#1066): a screen reader heard only focus move to Copy; "… is made. Copy the link
  now." is said too.
- **Screen readers on the records tabs, Settings and Sharing** (#1075): a records tab picked says its name, as a
  sidebar's group does; Settings' current group has an edge in forced colours, not its weight alone; the headings
  over a row's buttons (Sharing, the visit summary, Sign-in and security, Accounts and others) are named for screen
  readers; and Sharing's "Loading…" leaves the status line once it has loaded.
- **Focus after a save stays where you can see it** (#1077): Enter in General → Security's or Backups and logging's
  fields, through Confirm it's you, left focus on the page; it goes back to the field (cancelled) or the card's
  heading (saved). In a group of one section (Milestones, Workouts…) a save put focus on its hidden heading; it's
  on the group's heading now.
- **A menu's items wrap where they don't fit** (#1060): with larger text on a phone the drawer's ⋯ cut "Hide (results
  stay in Labs)" and scrolled sideways; every menu's items now wrap within it.
- **Sources fits a phone with larger text** (#1067): an upload's review widened Upload files past the screen (its
  Cancel and Add side by side), and in Find your provider focus stayed on the result chosen, scrolled off the screen;
  the bar's buttons wrap, and focus goes to the provider's details.
- **The heatmap's labels stay inside it with larger text** (#1071): at 320 px a row's name ran past the chart's left
  edge, and the counts' heading was crossed by a year's line; names shorten as far as they need, and the line starts
  under the heading.
- **Charts and switches with larger text on a phone** (#1074, #800, #806): glucose's hours ran together and its
  range's numbers sat over the curve, the Medications lane's names ran into their bars, and a switch's options were
  cut ("Birth to 2 years (WHO)", Settings' units) or scrolled with no sign (the Timeline's Newest | Oldest). The hours
  are thinned to what fits, the numbers placed clear of the data, the names over their bars with room, and every
  switch wraps on a phone, its options then their words.
- **Compare's third lab measured in forced colours** (#1081): its dotted line keeps its grey there, 3.6:1 to 5.8:1 on
  the system's background whichever way the system and the app are set, and is now checked.
- **Only this server's names are answered once public addresses are set** (#1064): a page elsewhere could point a
  name of its own at the server (DNS rebinding) and pass the cross-site check to guess sign-ins; a name that isn't a
  public address's, localhost or a home-network name (`.local`, `.lan`, `.home`, `.home.arpa`, `.internal`, or
  dotless) is refused and logged, and General → Host won't save a list that would refuse its own page. IP addresses
  always work; with none set, every name does, as before.
- **The 32-bit ARM check passes again** (#1083): its import check after the build still imported pycryptodome
  (`Crypto`), which #103 replaced with `cryptography` for encryption at rest, so arm.yml failed every run after the
  image had built. It checks `cryptography`'s AES-GCM, which the app uses, instead; the images are unchanged.
- **Your own medications, and your changes to those from the records, kept by the server** (#1091): a medication of
  your own (name, strength, dose and instructions, route, start, stop, status, prescriber, note), and your changes to
  one from the records, kept over what they say (the records untouched, a later pull never undoing them), are stored
  encrypted (schema version 46), put into the medications the page shows, and come with exports, backups and
  restores; owners and editors make them, under `/api/profiles/{pid}/medications/own`, `.../listed` and `.../hidden`.
  The visit summary, share links and the FHIR export read the same medications (yours in, your changes made, those
  hidden out), and a profile with nothing imported but a medication of its own opens on it.
- **Add a medication, and Edit one, on the Medications tab** (#1092): **Add a medication** is always beside Current's
  heading (and on the empty tab) and in the **Add** menu, from any page, opening on the Medications tab (so a new profile, nothing imported, can start
  with one), and a medication's drawer has **Edit**: name, strength, dose and instructions, route,
  start, stop (and **Stopped today**), status, prescriber and note. One of your own is yours to change; for one from
  the records the form starts from what they say, and once saved the drawer shows **Your change** beside **As listed**,
  with **Put back as listed** (and an Undo). The import page's typed-in medication stays, as a record-style listing.
- **Remove a medication** (#1093): in its drawer, **Remove** deletes one of your own (its logged doses kept, in Export
  everything, and back with Undo) and hides one from the records: it leaves Current, Past, Today, the lanes, the calendar feed, and share links'
  and the visit summary's medications and medication log, and the journal form's list (a share link's journal entry
  about it doesn't name it), its records stay in the profile (and in the FHIR export),
  and a later pull doesn't bring it back. Each says so with an **Undo**, which takes focus; **Hidden** on the
  Medications tab lists those hidden, each with **Show again**.
- **A schedule for each medication, with amounts** (#1094): a medication's reminders are now its schedule, set in its
  drawer: times each with an amount and unit (2 tablets at 8:00, 1 at 20:00, any number a day), the days, from and
  until, or As needed, and as many lines as it takes (every day at 8:00, and Mondays and Fridays at 20:00). Remind me
  puts a line in the calendar feed, which says the amount at each time with full details ("2 doses of 1 tablet" for
  two alike at one time). **Pause** keeps a line with
  its times but off Today, out of the counts and the calendar feed until **Resume**. Reminders set before are kept as
  schedule lines with no amounts, reminding as they did; one that was turned off is a paused line (schema version 47).
- **Each scheduled dose its own row on Today, with its amount** (#1095): two doses at 8:00 are two rows, logged one
  by one, each saying how much (and, to a screen reader, which: "first of 2"); As needed has Log a dose with its usual amount to start from; a dose with no time of
  the schedule (from Apple Health, or logged in the drawer) goes to the scheduled dose within two hours of it, else
  under Also. A logged dose keeps its amount and unit, which the visit summary lists too. The week, the drawer and
  the visit summary count the schedule's doses so far: "9 of 14 scheduled doses taken".
- **Connected sources are experimental and off by default** (#1096): an admin turns them on in Settings → Install →
  General → Experimental (or `CONNECTED_SOURCES=1`). Off, nothing of them is shown (Sources' portals and Find your
  provider, the Add menu's and the guide's Connect, Install's Connected-source apps and Provider directory), their
  routes are refused, nothing syncs, the directory isn't updated and nobody is contacted for them; connections and what
  they brought are kept and sync again once they're on. An install upgraded with a source set up or a connection keeps
  them on.
- **Where things are, by their new names** (#1076): Sharing → People's unknown username, the start's
  saved-settings-off message, `manage.py`'s restore messages (and which settings a restore keeps), the setup scripts
  and the TrueNAS, Unraid and CasaOS notes pointed to the old Admin and Account pages; they name Settings → Install →
  Accounts, General or Backups, and Sharing → Export everything. A phone's way back in Sources says "Sources
  overview", not a second "Overview" beside the bottom bar's.
- **General → Host says which names it answers at** (#1086): its ⓘ and the README name them once public addresses are
  set, say that a home-network name on a domain of your own (split DNS) or a Tailscale name is refused until it's
  listed, and how to list it; an IP address written with a final dot (`192.168.1.5.`) was refused, and is answered
  like any other.
- **Sign out all other devices counts your calendar feeds, and a disabled account isn't offered Make admin** (#1078):
  its question said your calendar feeds were turned off too even with none; it now says how many, as Change password's
  line does, and nothing of them with none. A disabled account's ⋯ menu no longer offers Make admin (enable it first).
- **Lab name matches are each profile's, in This person, said plainly** (#1097): owners and editors see and change
  their profile's matches under Settings → This person → Labs and ranges (viewers read them), each with where it came
  from and how many results and imports it covers; Install keeps only an admin's for every profile. A match is added
  there for any lab, or from a lab's panel on Labs (Same test as…), through one picker of the profile's tests and Keep
  as its own test; adding or changing one can move the results already saved too, charted with the test without
  changing the records, and Remove leaves them where they are; each has an Undo. Keep separate at a review, beside a
  test it offered, is remembered like a match. Export everything carries the matches and the moved results.
- **A fresh install starts empty; the demo is a profile of its own, on request** (#1101): setup no longer loads the
  fictional demo into the first account's profile, so that profile has no records and the getting-started guide opens.
  Setup's **Also add a demo profile** box, or Settings → Install → General → Demo profile, adds **Demo (fictional)**
  beside it (listed last, named so in the profile menu and under its records), and **Remove demo** deletes it and
  everything in it, and no other profile. An install whose build is already the demo keeps it.
- **A vital reported in another unit is said in its chart's unit** (#1102): a C-CDA document's temperature, height,
  pulse and blood pressure showed their value as written with the chart's unit after it ("37 Cel °F", "175 cm in");
  Labs, the Overview and the visit summary now say the converted value ("98.6 °F"), with "Reported as 37 Cel" beside it.
- **An import's review never offers HDL as LDL** (#1102): its lab-name matching offered "Maybe: LDL Cholesterol" for
  HDL Cholesterol. A name is never offered for one a qualifier tells apart (HDL and LDL, free and total, direct and
  calculated, ionized), nor for a test whose LOINC code isn't its own.
- **One LOINC code, one chart, for vitals** (#1102): a FHIR file's "Diastolic blood pressure" and a C-CDA document's
  "Blood pressure, diastolic" (both 8462-4) were two charts. A FHIR import names a vital by its LOINC code first, as
  C-CDA does, in the same unit (a temperature in °C and a height in cm converted, as reported kept beside them).
- **An import's review says its dates in the person's time zone** (#1102): it listed each record on its source's date,
  so a stay from 21:40 in Chicago was a day before the Timeline's for someone in London; it now says the same day the
  Timeline and Overview do.
- **A test keeps the chart it's in when an import names it anew** (#1102): after this release names a FHIR file's
  blood pressure "Blood pressure, diastolic" (by its LOINC code) and knows more lab names ("HDL Cholesterol"), a
  profile's next import put new results beside the old chart ("Diastolic blood pressure", "HDL"). An import, a sync or
  records typed in now file a test the profile charts under another name (the same LOINC code, or a name for the same
  test) in that chart, in the same unit, unasked.
- **A FHIR file's results outside a report name no panel** (#1102): they were grouped as "Lab results", so its LDL
  Cholesterol sat there on Latest and a spreadsheet's HDL Cholesterol alone under Other; such a lab now goes in the
  panel another import gives it, else Sanguity's (Lipids).
- **One unit spelled two ways is one chart** (#1102): a FHIR file's platelets in 10³/µL and a spreadsheet's in K/µL
  were two series in Latest and the Overview; counts in thousands or millions however written (10*3/uL, 10^3/uL,
  x10E3/uL, Thou/uL) and mm[Hg] are each one unit now, for charts and for lab-name matching.
- **A restore keeps every record's id** (#1104): a backup now keeps the setup build's files' own times and a restore
  puts them back, so the app no longer loads the build again at its first start after a restore, which gave every
  record a new id and listed a Setup build import at the restore's time (a backup made before this still does, once).
  A disaster recovery (no database to restore over) says before you type yes that everything is the backup's, not
  that today's accounts are kept, and leaves no empty before-restore folder nor says data was replaced. A data folder
  the restore can't write gets a plain message, nothing changed, not a Python traceback. Check a backup's rows table
  says the live data has changed since only when a count differs. The README names every Settings page with its part
  (Settings → Install → Backups, → You → Sign-in and security, → This person → About this person, and so on).
- **A newcomer's first steps: setup and the guide** (#1103): setup says the code is also in `setup-code.txt` in the
  data folder (TrueNAS, or run from source); the guide's first records step says where an export comes from (MyChart,
  Apple Health's Export All Health Data, Blue Button), and shows an upload left at its review again after a reload, as
  Sources → Waiting for you does; a phone's step waits for its first upload instead of being done once its secret is
  made; and an admin has a step to keep a copy of the encryption key elsewhere and turn backups on.
- **Lab names matched less, and units as people write them** (#1103): a visit's vital signs (blood pressure, heart
  rate, height, temperature) are no longer lab names to match; lab-aliases.json knows more spellings of the lipids,
  HbA1c, TSH and eGFR (CKD-EPI); a first import into a profile with no labs yet shows its names to match closed, as
  optional; a text result ("Negative") counts as a result, and "for 3 tests" is said only where there are fewer tests
  than results (it was "5 lab results in 6 tests"); skipped FHIR records and attachments are named in plain words, not
  "Observation (social-history)" or "inline base64". Units are shown as on a printout everywhere (10³/µL, not
  10*3/uL; mmHg, not mm[Hg]), by one rule, on the pages and in the visit summary's PDF.
- **The phone, schedules, share links and a few words** (#1103): Sources → Phone and watch calls the Android app by
  its name now, Life Dashboard (formerly Life Dashboard Companion), links its store (F-Droid) and warns when the upload address is localhost or 127.0.0.1, which a phone can't reach;
  a new schedule's Remind me starts off without a calendar feed, saying one is needed; a share link's Records from
  starts empty (every record), and on a phone its sections are named without their long descriptions; an upcoming
  date over 24 months away is said in years ("in 72 years", not "in 867 months"); a key-lab tile has no sparkline
  under two results; Type records in puts the open form above the kinds' chips on a phone; and on a phone's bar a tab
  with nothing in it (Body and activity with no phone data) gives its place to Labs, unless the tabs' order was set.
- **In-range results, grey or green** (#1108): Settings → You → Display → In-range results, each person's own: Grey
  (the default, as before) or Green for the Labs heatmap's in-range cells, from the page's first frame; green means only
  inside the range the report gave, out of range stays red with ▲/▼, and forced colours are unchanged.
- **A document's PDF on Android no longer opens a tab on its own** (#1113): a Chromium browser on an Android tablet (Vivaldi) that says it can show a PDF in a page handed the drawer's PDF to a new tab unasked and left the drawer blank. On Android the drawer now always shows the PDF's name and size with **Open the PDF**, which opens it only when pressed; desktop browsers keep it in the drawer.
- **One spot over time** (#1139): a journal photo can be tagged with a named spot ("Left forearm mole"), an earlier
  one or new, in its entry's form; a spot's panel shows its photos oldest first, any two side by side or one over the
  other with a slider (arrow keys, touch, said with both photos' dates and notes), each with its date and its entry's
  note, and nothing said about the pictures. Spots can be renamed and merged, and a photo taken off one; they're in
  backups and "Export everything" (schema version 50).
- **Family history** (#1134): relatives and their conditions, with the age each began at and whether the relative is
  living or died (and at what age), read from FHIR's FamilyMemberHistory and a C-CDA's Family History section (no longer
  skipped; a re-import adds no copy) or typed in. The Overview's Health record lists them by relative; owners and
  editors add, change and remove their own entries and hide (never edit) the records', each with an Undo. The visit
  summary has a Family history section, ticked at first; the FHIR export writes FamilyMemberHistory; Export everything
  carries the entries. Facts as recorded, nothing worked out from them.
- **The page owns the settings it changes** (#1120): no deploy template, compose file, `.env.example`, the all-in-one
  container or the image sets the public addresses, phone upload address, sign-in lengths and idle sign-out, security
  limits, activity days or connected sources by default (each a commented example), so a fresh install's Settings →
  Install → General can change every one; one set in `.env` or an app form still wins and pins it. deploy/check.py checks it.
- **Lab name matches in one place** (#1114): Settings → Install → Lab name matches is gone; each profile's card (This
  person → Labs and ranges → Lab name matches) lists the matches an admin made for every profile under For every
  profile on this server, an admin's to keep, change or remove there with an Undo, read by everyone else; the palette
  and old addresses open the card.
- **The records page's foot** (Fixes the owner's report): the page ends at its footer (a toast stack or a page's bar
  not drawn no longer pads the end by a whole window); the "Not medical advice" notice is centred; the foot names the
  version (General → About for an admin), links the source code and where to report a problem, and says when the
  records were imported in place of the build's file name.
- **Passkeys never left blank** (#1117): when your passkeys can't be loaded, Settings → You → Sign-in and security
  says why, with Try again. Before, it showed only the card's heading: no list, no Add and no message. The list and
  Add are drawn separately. A browser that can't make passkeys at an https:// address now says that, not "open its
  https:// address".
- **Settings that need a restart, kept safely** (#1121): the upload, connected-source and Health Link limits, the
  password checks at once, the trusted proxies, the receiver's time zone and unclaimed data's days and how long what a
  restore replaced is kept are read at start from `server-settings.json` in the data folder (0600; the environment
  still wins), each bounded. A change is tried at the next start and kept once the server has been up and serving
  for 30 seconds; a start that stops before that, or isn't healthy in 3 minutes, falls back to the last values
  that worked and records why. `POST /api/settings/install/restart` (admins, the fresh check, logged) stops the app for
  Docker to start again, the receiver restarts itself on its own change, `server.manage config show|reset` covers them,
  and `deploy/check.py` checks every template restarts unless stopped (Unraid's now passes `--restart unless-stopped`).
- **General → Needs a restart** (#1121): those settings changed from the page, each bounded, saved from the bar and
  marked **Restart needed** until **Restart now** (asked first, the fresh check), which waits for the server to answer
  again and reads the card back; one set in `.env` is plain text with its variable; a start that went back to the
  values before says so, with why.
- **Follow-ups from a visit** (#1138): your own list of things you were told to do ("book the MRI", "repeat bloodwork
  in 3 months"), each with an optional date (a date, or a number of days, weeks or calendar months after the visit),
  the record it's about, and done or not; added from a record's drawer or Add → Follow-up, listed on the Overview's
  Follow-ups card and in the visit's drawer ("You noted: … by …", "date passed", never "overdue"), and in the calendar
  feed as "Sanguity follow-up" unless that one is set to show its words. Encrypted (schema version 56), in backups
  and Export everything, and put back from an export.
- **Records requests** (#1133): a log of each request for your own records, who it went to, when and how (portal,
  email, fax, post, in person), counted down to the response date of the rule you pick (US HIPAA 30 days plus a 30-day
  extension, UK/EU GDPR one calendar month plus two, or your own days), in your time zone: "Sent Mar 3 · response due
  by Apr 2 (US HIPAA, 30 days)", "Extended to May 2", "Past the date you set". Its letter is drafted on the page (your
  name, date of birth, the records and format wanted; the law named only for a named rule) to copy, download or print;
  once the records come, it's linked to their import (from the import's result, or picked), "Received …, imported N
  records". Open ones are a line each on the Overview's Follow-ups card, the response date is in the calendar feed as
  "Sanguity records request" unless you choose to show who it went to, and requests are encrypted (schema version 57),
  in backups and Export everything, and put back from an export. Add → Records request starts one.
- **General: what can't be changed never looks changeable** (#1119): a setting the server's environment sets (Host's
  public addresses, Security's, the Sign-in provider's client secret, the days of activity kept, the phone upload
  address, connected sources, Needs a restart's) is its value as text, never a greyed or read-only field, with a "Set
  in .env: VAR" tag, its own help, and where this install's settings are to change it or take it out; read-only facts
  are text with "Set by: …" under them, the same on every card, the receiver's time zone and days pointing to Needs a
  restart; the internal port and bind address and the Secure cookie moved to About (the trusted proxies and password
  checks at once are Needs a restart's), whose limits point there and are tagged where the environment set them; Security and
  the Sign-in provider say what applies at once and what waits for Save; and Host's Passkey names shows each name and
  its count again (it showed "[object HTMLParagraphElement]").
- **Accounts and sign-in** (#1119, the owner's decision): Settings → Install → Accounts is Accounts and sign-in: People
  (the accounts list), then Sign-in rules (General → Security before: requiring two-factor sign-in, a sign-in's
  lengths, wrong tries, who may create profiles, password lengths, a one-time password's days, the fresh check) and
  Sign-in provider (OIDC, General's before). General keeps Host, Backups and logging, Phone receiver, Needs a restart,
  Experimental, Demo profile and About. The old addresses (#gen-security, #gen-signin) open them there, and the
  palette finds them by the same words.
- **Install in order** (#1153, the owner's decision): Settings → Install is General (Host, Phone receiver,
  Notifications, Needs a restart, Text recognition, Demo profile), Accounts and sign-in, Backups (with Folder and key,
  General's before), Logs and activity (Logging, how long activity is kept, then Install activity), Connected sources
  (experimental: the switch first, General → Experimental's before, then Set up a source, the sync defaults and the
  Provider directory; while it's off, the switch alone and why), Outside connections and About (General's before, the
  footer's version opening it). The old addresses (#gen-backups, #gen-experimental, #gen-about, #apps, #directory,
  #installLog, the Admin page's) open each there, and the palette finds each by its old words and its new title.
- **PDF lab reports and Health Links are labelled experimental** (#1122), as connected sources are: Add's Paste a
  Health Link (experimental), Sources' Health Link card, its line on the Overview, a link's preview and its import's
  card, and Upload's words on Quest and Labcorp PDFs; a PDF's review says "Experimental: check each value against the
  PDF before adding."
- **The newest reading is drawn on Body and activity's charts** (#1155): a blood pressure, temperature, oxygen or
  glucose reading typed in or sent by the phone after its last day ended every period before it (its mark not drawn,
  its tooltip found at the edge); a long period's first and newest weeks, whose Thursdays fall outside it, are drawn
  at its ends; a week alone is a dot.
- **Labs opens on Latest** (#1160, the owner's request): Latest is the first of Labs' views (Latest, Chart, Heatmap,
  Compare) and where Labs opens at every width till another is picked (Chart was, wider than a phone); `#labs-chart`
  and the other views' addresses open theirs, and the command palette finds Chart by name.
- **Medications: Stopped taking** (#1161, the owner's request): your own medications and the records' have Stopped
  taking in their drawer (the day, today unless changed, and why in your own words, optional): the medication moves
  from Current to Past with its dates and reason, its history and doses kept, and its schedule ends that day (Today,
  the calendar feed, notifications); Started again takes it up from a day, the time before kept, the days between
  giving no dose (none counted as missed, in the calendar feed or notified); each has an Undo.
  It's kept by the medication, as your other changes to the records' are, so a re-import keeps it; records that later
  give an end date show as stopped the same way. The visit summary and the emergency card list current medications
  only, and the FHIR export says stopped, with the end date and the reason.
- **Configured like Sonarr and Radarr** (#1158): the settings file is the one source of truth for every server setting,
  each changed under Settings → Install (the Secure sign-in cookie, the zip ratio and the timeouts for other servers now
  too); `.env` and the templates hold only the container's own variables (TrueNAS's and Unraid's two old fields kept,
  as legacy, for this release). An upgrade takes what `.env` still sets into the app once (Install activity
  and General say which), then ignores a change there with a warning; `python -m server.manage config set NAME VALUE`
  joins `config reset`. The sign-in provider's fields and the notification token may be kept in the environment on
  purpose (`NAME` or `NAME_FILE`), and then win, shown locked.
- **Settings → Dashboard by tab** (#1165): a section per tab it changes, each named by it with a link to it:
  Overview (Start from a condition, key labs, home readings), Labs (Lab charts before: the labs charted at first and
  saved views), Body and activity (Workouts, a group of its own before), Costs (the tax year's first month, chosen on
  Costs until now) and Tabs. Every lab in the records is listed to tick, by panel, searchable, each with its results
  and latest date, "6 of 12 labs chosen"; a change says what it did, with an Undo where it took something out; the
  control used stays where it was on the screen, and Save leaves the sections drawn as they are. #activity,
  #sec-trends and the palette's words find each part.
- **One page for the profile** (#1166, the owner's decision): the profile menu's Sharing is "<name>'s profile" ("My
  records' profile" for a name ending in s), first in it, then its Emergency card, Sources, the profiles to switch to
  and New profile. Its page has About (About this person, Insurance
  cards, the Emergency card, Milestones, Rename or delete), Dashboard and labs (Dashboard, Labs and ranges) and
  Sharing (People, Share links, Calendar feed, Visit summary, Export everything, Activity), each group as it was:
  the profile's settings said to be this profile's, a viewer's shown as they are, Rename or delete its owners'.
  Settings keeps You and Install. Settings' old addresses (`#about`, `#dashboard`, `#labs`, `#profile`...) and the
  Sharing page's open each there, the palette finds each by its old place's name and its new title, and a Units
  change in Display reaches an open profile page in another tab.
- **Same result works when two imports give a series one key** (#810): two copies of a result whose imports named
  its series alike (both by LOINC, or neither with a code and the same name) had one point key, so Same result and
  Not the same failed with a server error. A pair with one key is now stored with each copy's import too.
- **Labs' list has every lab, one result or more** (#1033): a lab with only one result was left out of the list, so
  a Ferritin shown in the Overview's key labs and in Latest couldn't be picked to chart. It's listed now ("1 result")
  and charts as its one point.
- **Insurance claims' marks on the Timeline can be seen** (#612): shown, they were drawn in the charts' axis grey,
  about 1.8:1 on the card. They're in the muted ink now, with their icon, 5.6:1 in light and 6.2:1 in dark, and the
  system's text in forced colours.
- **The reference band's edges can be seen, and aren't gridlines** (#671): drawn in a faint ink, they were 2.0:1 on
  the card in light and 2.6:1 in dark, close to the gridlines. They're in the fields' edge grey now, 3.6:1 and 3.7:1,
  on the charts, a lab's panel, Compare and the Legend's key.
- Read the card works behind the container's nginx (#1177): its photo gets a card photo's 25 MB, not the API's 64 KB
  (413 before), at nginx and the built-in HTTPS listener alike; a test keeps the two the same for every API route.
- The outbound proxy's password through a key rotation and a restore (#1177): resealed with the new key; one sealed
  with a key since removed reads as none saved (the log says to set it again), not an error; a restore keeps today's,
  as it keeps the proxy, and a disaster recovery takes the backup's and names it.
- The notification server's saved access token, sealed with a key since removed, reads as none saved (the log says
  to set it again), not an error on every notification (#1177).
- Backups hold the server's own files (#1177): `server-settings.json` and built-in HTTPS's certificate and key (the
  key sealed with the data key). A restore leaves today's in place; one with no database to replace puts the backup's
  back where the data folder has none, and names them. The README said a backup had them before it did.
- **No "Needs a restart" section** (#1173, the owner's decision): each setting that needs a restart is in the Install
  section an admin looks in (Host, Phone receiver, Notifications, the new Uploads and Health Links, Text recognition,
  Sign-in rules, Sign-in provider, Backups, Logging, Sync defaults, Provider directory; the proxy on Outside
  connections), marked "Applies after a restart". Saving one asks "Saved. <setting> applies after a restart. Restart
  now?" (Restart now, Later), and while changes wait one bar over Install says which, with Restart now, until the
  server has restarted. New values are still tried, then kept once healthy. `#gen-restart` and the palette's words
  find each setting in its new place. The README, docs and deploy templates name each place as it is now (and no
  longer say to set in `.env` what's set in the app); a test fails when one names a place that doesn't exist.

### Removed
- The old single shared login (`auth/htpasswd`): sign-in is by account.

### Fixed
- Costs: two payments of the same amount to the same payee a few days apart are counted as one only with evidence
  they're the same payment (typed in and from a file or records, the same day, or the same reference), paired one to
  one; otherwise both count, and the payment's editor offers "Same payment" (#1193).
- Costs: a bill with no claim (self-pay, "no claim yet", or its claim's import undone) leaves the Summary's Not yet
  paid once its payment is typed in or uploaded, matched to the bill by provider, amount and date (#1193).
- Saving a journal entry from a page that read it before it was changed elsewhere no longer deletes the photos added since, or takes them off their spots (#1206): the save is refused (409), saying so, with Load it again, which keeps all that was typed (a photo sent from the refused form too) and any photo added since.
- An emergency contact added, moved or removed on About this person is no longer lost to a change made from a page that read the contacts before (#1206): the change is refused (409), saying so, and the contacts are shown again as saved, a contact being typed kept.
- A double tap or double click on Save, Taken, Add or Enter pressed again no longer adds the entry twice (#1206: a schedule line, a dose, a bill, an insurance plan, your own medication, a follow-up, a journal entry, a family entry, a records request): the button is held while the change is on its way, on every page, and the server answers a create sent again with the same key, from the same sign-in, with the first one's reply, while the first is unanswered (the same typed again after it is answered is a new one).
- Today's medication doses no longer log a dose a day early when the list was drawn before the person's midnight and tapped after it (#1206): the time is the tap's, day and time alike; a tap on a list whose day is over logs nothing and says so; and the list is drawn again when the day changes (the page left open, or brought back the next morning).
- A blood type result is read only when its words say it plainly (#1192): "O Rh-positive" is O positive (it was read as O negative), and a result that says both Rh readings ("O POS, antibody screen NEG") or more than one ABO group is shown as reported, never guessed, under About this person and in the emergency card's suggestions.
- The PDFs (the emergency card, the visit summary, the tax report) print a character their fonts lack as what it says (#1192): ⅓ is "1/3" (it printed "13"), μg "µg" (it printed "?g"), ㎍ "µg" (it printed "g"), ≠ "!=" (it printed "="), and "?" when nothing says it; the emergency card's editor says, before Download PDF, each character the printed card shows otherwise.
- The emergency card is no longer saved over by a page that read it before it was changed elsewhere (#1192): Save is refused (409), saying so, with Load the saved card; and Download PDF reads the card again first, so a printed card's QR code is always of the card as it's saved.
- A restore that keeps today's access no longer deletes every person's visit-summary questions draft: each is the
  backup's, kept for everyone who may still see the profile (#1189).
- `server.manage reencrypt` writes the watch receiver's secrets file again with the newest key, as the app's start
  does, and no longer says older keys can be removed while the receiver's files still need one: it says how many do
  and to restart the receiver first, whose start re-encrypts its cycle.json too (or that it can't tell, without the
  receiver's folder); `setup new-key` says to restart the receiver as well (#1189).
- Fix date on a hospital stay or visit whose start has a UTC offset and whose end has none (a FHIR stay still
  admitted, a date-only end) no longer makes the profile's records fail to load: the end moves with the start, and an
  edit that can't be applied is listed as not applied instead (#1190).
- A Sanguity export uploaded again (or on its own profile's import page) no longer adds its records without source
  keys (the setup build's, the demo's) a second time: they are found as already there, whatever import brought them (#1190).
- A lab put under another test (Same test as…) on a profile kept in step with the setup build stays there after the
  build is loaded again, and its Undo still splits it out (#1190).
- Every text result of a test is kept from an import, not only its latest 50: older ones are no longer left out of
  Labs with no word of it, nor counted as new when uploaded again (#1190).
- A key-document mark stays on its document once the document is renamed, re-dated or moved to Documents, on records
  without source keys (the setup build's, the demo's); one renamed or moved first can be marked (#1190).
- A claim's HSA/FSA tag on Costs, a payment said to be for it and a bill lined up with it stay on the claim once it's
  renamed or its date fixed, on records without source keys (#1190).
- A payment counted once because it arrived two ways (typed in and in a payments file) is still counted once after
  Export everything is loaded into a profile: an export says which import each payment came from (#1190).
- Undo of removing your own medication brings back the times it was started again, so one taken now returns current, not stopped at its first stop (#1191).
- Stopped taking stays on the day it was made when the records list the medication again later: the new prescription is current and its doses scheduled, not stopped on its own day with the old reason, and stopping it too keeps the first stop (#1191).
- A medication of the records renamed (by you, or by its source updating it in place) keeps your changes to it, Stopped taking, Started again, Edit's and Hide among them, as it keeps its reminders and doses; undoing the rename puts them back (#1191).
- Medications whose names differ only after a digit (Vitamin B12 and Vitamin B6), and a drug and its combination product (Amlodipine, Amlodipine-benazepril), are two medications, each current, no longer one with the other as an earlier dose; strengths of a name that starts with a form word (Potassium chloride ER 20 and 10 mEq) are one. Reminders, doses and your changes saved before are keyed as their medication is now, once at start-up and as an export from before is loaded (#1191).
- Built-in HTTPS serves `/connect/return` (and the old `connect.html`) as nginx does: a connected source's sign-in
  on an install reached at that listener came back to a "Not Found" (#1188).
- A profile whose only records are payments (a payments spreadsheet uploaded, or payments typed in) opens again: the
  records' span counts each payment's day, as it counts a bill's, and a span with no day at all ends today (#1199).
- A payments spreadsheet with both signs is read by the file as a whole: the sign most amounts have is money paid
  out and the others refunds (a budgeting app's export with one refund row no longer turns every payment into a
  refund, nor adds an overlapping export's payments again); a bank's Debit and Credit, a budgeting app's Outflow and
  Inflow, or a Transaction Type say it row by row. A blank or unknown Transaction Type (POS) goes by the file's
  signs, a Yes/No Refund column isn't money in, and an HSA's Deposits (contributions) aren't refunds. The review says
  how it read each file, and reads it the other way with one button (#1199).
- Costs' tax-year report says the year's figures after a change to the payments or bills (a payment marked as two,
  a bill saved), not the ones fetched before it, so its line always says what the zip holds (#1199).
- A profile whose only records are a problem typed in, an upcoming appointment or a relative's family history opens
  every records tab (it showed nothing, "Invalid time value"): its periods run from a problem's since date, or today,
  to today, and the Timeline says what would be there instead of an empty chart (#1207).
- The visit summary's medication log counts each medication's doses against its own schedule, your own and renamed ones too, named as the Medications tab names it, and counts a renamed one's doses once (#1200).
- A follow-up marked done, or a records request received or closed, no longer drops out of reach: the Overview's
  Follow-ups card lists them under Done (n), each opening its drawer to read, change, reopen or remove it, and the
  search palette finds every follow-up and request; open follow-ups past the first four are listed too, where "2 more
  noted" was words only (#1201).
- A file holding only family history can be saved: its review counts and lists the relatives ("Mother · Type 2
  diabetes mellitus") and its button adds them, where it showed nothing and a disabled "Nothing to add"; in a file
  with other records, the review, the result, Import history and the Undo now say the family history it brings (#1201).
- An Overview key-lab tile says a change as Labs > Latest and the lab panel do, to the places its results are printed
  with: PSA 0.018 then 0.021 was "no change" on the tile and "↑ 0.003" on Latest, and 0.012 then 0.018 "↑ 0.01" (#1201).
- Changing a journal entry with photos to a Mood no longer deletes its photos, and the spot whose only photo it was,
  with no word: a mood has no photos, so the form says so as Mood is picked and the server keeps the entry as it was;
  remove its photos and save first, or add the mood as an entry of its own (#1201).
- The TrueNAS and CasaOS templates name image 0.2.0, the version released, not 0.1.0, which was never published;
  `deploy/check.py`, which release.yml runs with the tag's version, fails when a template names another (#1195).
- A child's growth percentiles are in the visit summary and share links on every Docker install again: the server
  finds the page's growth tables where the released image (nginx's folder) and a checkout install (`/srv/www`) keep
  them, not only beside `server/` (#1195).
- On an install from a git checkout, "What is this test?" links show again: compose.yaml mounts `lab-test-pages.json`
  for the app, where `/api/lab-test-pages` answered 500; `deploy/check.py` checks it mounts every file the server
  reads that the released image copies (#1195).
- The README's command for rebuilding the data after adding exports is `docker compose run --rm setup`: `... setup
  rebuild` asked Docker for a program named `rebuild`. `deploy/check.py` checks every `docker compose run` the docs
  and messages give runs a program, or the service's own command (#1195).
- `compose.release.yaml` publishes built-in HTTPS on the port `HTTPS_PUBLISHED_PORT` in `.env` picks. It was
  `HTTPS_PORT`, the app's own HTTPS port setting, and `.env` reaches the app: 9443 there made it listen on 9443 inside
  its container while compose forwarded to 8443. From 0.2.0-rc.1 with `HTTPS_PORT` in `.env`: take 0.2.1's
  `compose.release.yaml` and rename that line of `.env` to `HTTPS_PUBLISHED_PORT`; if built-in HTTPS couldn't be
  reached, set the HTTPS port back to 8443 under Settings → Install → General → Host. `deploy/check.py` fails when a
  compose file asks `.env` for a setting's name (#1222).
- A release is published only once anyone can pull its image: release.yml's last job asks GHCR for an anonymous pull
  and fails while the package is private; CONTRIBUTING.md's Making a release says it must be public (#1195).
- The emergency card's editor no longer scrolls sideways on a phone with larger text: each line's box, move and Remove
  buttons stay on the screen, the buttons under the box at 320 to 412 px (#1197).
- Settings → Notifications: the topic's address wraps instead of running past a phone's screen, and so does any long
  address, path or word elsewhere (#1197).
- Dashboard → Key labs on a phone with larger text: each lab's name keeps its room, its count and ⋯ under it, instead of
  a letter or two a line (#1197).
- Placeholder text at 4.5:1 in both themes (it was the browser's grey, 3.49:1 in dark), and a medication schedule's
  Amount and Unit labelled on the screen, not by their placeholders alone (#1197).
- Forced colours: a selected option, the records tab shown and a pressed button keep the system's highlight while the
  pointer is over them (their label was 1.1:1) (#1197).
- A payment's "These are two payments" leaves focus on the editor's Save, not on the page (#1198).
- Saving a Labs view leaves focus on the views picker, not on the page; a refused save keeps it in the form, with the name typed (#1198).
- A records tab or view picked in the command palette from inside another tab (an Overview tile) puts focus on the
  tab's link in the bar, where it can be seen, not on the page (#1198).
- Turning off two-factor sign-in says so, with how many other devices it signed out (its reply now counts them), and
  removing a passkey always says "Removed." (#1198).
- Where you're signed in: each Sign out is named for its device, its address and when it was last active, and
  signing one out says which (#1198).
- Two-factor sign-in's recovery codes, with larger text, go to one column where two don't fit side by side; they
  overlapped and ran past their box (#1204).
- First-run setup's "Long enough" goes under the password's hint where it can't fit beside it; with larger text it ran
  off the card and the page scrolled sideways (#1204).
- Calendar feed: Done leaves focus on Get a new address, and Turn off my feed and an owner's Turn off in the feeds'
  list on the next feed's Turn off or Create my calendar feed, not on the page (#1204).
- Import history's category rules: Remove leaves focus on the next rule's Remove, else the heading once none is left,
  not on the page (#1204).
- Removing a passkey with no other device signed in and no calendar feed says "Removed." too, now checked (#1204, fixed
  with #1198).
- Costs: removing a plan year or a bill says "Removed the plan year from …" or "Removed the bill from …", and leaves
  focus on the next bill's Remove or the card's Add button, not only "Saving…" with focus on the heading (#1204).
- A start on a new database, or one that never gave out the numbers of the profile folders it finds (sanguity.db
  deleted, or removed when it was damaged), no longer deletes those folders, uploads, documents and photos with them,
  as a deleted profile's: the app and `server.manage` stop before changing anything, naming the folders, and say to
  put the database back or restore the backup they belong with (#1215).

### Security
- A restore keeps today's access by profile, not by profile number: where today's profile N is another profile than
  the backup's (made on another copy of the install, or a number given again by an older version), its members,
  share links, calendar feeds, notifications and phone secret no longer go to the backup's profile N, which comes
  back with nobody's access, and the restore names both (profiles carry their own identity, schema version 59, #1189).
  A backup with no phone and watch data has the receiver set today's profile N's aside as it starts, not left for
  the backup's profile N to read.
- A browser two accounts have signed in from counts each account's wrong passwords apart: one person's sign-in
  there no longer clears the count of guesses at the other's account (#1187).
- A made-up username at sign-in ("2fa|1", "pw|name", "setup") can no longer hold up an account's code step, its
  password checks or setup: every throttle key is built in one place, each step under its own name, with what was
  typed escaped (#1187).
- A sign-in with the provider passes the fresh check only while its ID token's auth_time is within the fresh-check
  minutes: Log out, then Sign in with… on a browser the provider still knows no longer counts as having just
  confirmed it's you (#1187).
- Returns from the sign-in provider whose state matches nothing are no longer counted by its throttle, and a browser
  that has signed in here before counts its own failures: made-up returns from behind a shared address can no longer
  shut everyone at it out, with Sign in with OIDC only on too. Nor are they kept as failed sign-ins, nor a return
  started in another browser counted: only what reached the provider is. A passkey's answer is counted the same way,
  and the fresh check's passkey on its own account (#1187).
- After a provider's sign-in with one factor, a passkey's tap alone keeps the provider's sign-in time: only a passkey
  that verifies the person, or a code, counts as having just confirmed it's you. A provider sign-in without
  `auth_time` never counts so, and Sign in with OIDC only goes on only for an admin with a code or a passkey, or once
  the provider sends `auth_time`; until it does, an admin's last code or passkey can't be removed while it's on (#1187).
- The gateway takes a host's name in one form for its permits, its blocks, the outbound proxy and the lookup: a name
  with letters outside plain ASCII (a fullwidth letter or dot, a soft hyphen) is refused, so it can't reach a blocked
  host or go around the proxy, and a trailing dot is dropped, so the block holds; an IPv4 address written as one number,
  in hex or in octal is refused, and a public IPv6 address goes through the proxy like any other host (#1188).
- The old addresses (`account.html`, `admin.html`) no longer send the browser wherever their `#` says: only to
  the app's own pages and groups, so a link naming the install can't open someone else's page (#1188).
- nginx's error log no longer writes a calendar feed's token (nor an upload's file name or a sign-in
  code) to docker's logs when it refuses a request or can't reach the app: those locations keep no error log (#1188).
- Sign out all other devices and removing a passkey make the person's notification topic new, as a password change
  does, so a lost phone's ntfy app stops getting "a dose is due for <name>"; the reply and the page say so, to
  subscribe again (#1194).
- A follow-up's words or a records request's addressee, set to show in the calendar, show only in the feed of the
  people who ticked it, each for their own feed, never in another member's (a viewer's Minimal feed included); a
  save changes only the saver's own choice, one whose chooser can no longer view the profile ends, an owner can end
  anyone's, and one ticked before is its author's while nobody else has changed it since (#1194).
- An uploaded Apple Health export whose file isn't named export.xml (an iPhone in another language's, or a renamed one) is written again without sexual activity, and its cycle records while tracking is off, as an export.xml is, and one an older version kept is written so once at the first start after updating; only an .xml that is an Apple Health export is read through, so an upload of thousands of a portal's .xml files finishes quickly (#1205).
- Export everything with "Include the cycle records too" left unticked hands out each uploaded Apple Health export without its cycle records and basal body temperature, and an uploaded Sanguity export without its cycle/cycle.json, and its README says so: an upload kept while tracking is on held them (#1205).
- Turning cycle tracking off, or deleting what's kept, is carried on at the next start when a stop cut short its rewrite of the uploaded Apple Health exports, and a rewrite that fails (no room for the copy) is no longer passed over: the deletion isn't done until it is, the card says so and each start tries again; an upload whose rewrite fails isn't kept; done again at a start, it leaves alone what was uploaded or imported after it was asked (#1205).
- A page left open no longer keeps showing the records once its sign-in has ended, whether idle sign-out ended it or
  the sign-in's own length did (12 hours, 30 days with a second factor; so with idle sign-out off too): it clears what
  it shows and goes to the sign-in page, and a page in use stays signed in. With something written there and not
  saved, nothing is thrown away: the records and the form go out of sight, the text kept, and the page asks to sign in
  again in another tab, then shows the form again to save it (or leaves without saving, if asked to). Someone else
  signing in in the same browser doesn't bring the page back for them (#1202).
- A few kilobytes of crafted spreadsheet, FHIR or MyChart text no longer stop the whole server while an import reads
  them: every pattern the importers match text with runs in time linear in it (a spreadsheet's Date, Time and value
  cells, a FHIR narrative and references, HTML tags, a unit's brackets, a lab report's lines), as do the FHIR export's
  for a fill's supply and quantity and the medications list's, which reads it each time a profile's records are put
  together, and a test times each one on crafted text (#1186).
- A record titled with a long run of spaces no longer stops the whole server each time its profile's records are put
  together: a title over 300 characters isn't matched as a billing description, chart activity or reminder, those
  patterns are linear, and an import whose title, lab name or unit is over 4,096 characters is refused (#1186).
- A 288-byte Apple Health export no longer takes gigabytes of the server's memory: a step, distance or active energy
  record spanning more than 8 days is skipped, and the import's warnings say how many, instead of being split into
  each of its days (one from the year 1 to 9998 was 3.6 million) (#1186).
- A zip inside an uploaded zip (a MyChart export's visit records) is held to the same zip-bomb rule as the zip that
  was sent, at most 512 MB of it is read, and its visit records, like a C-CDA upload's documents, are read one at a
  time, each of at most 3,000,000 tags: a 40 KB export took 1 GB of the server's memory (#1186). What is read is
  bounded too, however it was packed: a visit record at most 16 MB, a C-CDA's tree (CareSpace's CCD's too) refused
  as it's built past about 320 MB, its text counted with its tags, a visit record's health system read from its
  header's first 20,000 elements, and an upload's JSON (FHIR, CareSpace, MyChart, Sanguity's own, an insurer's
  claims) refused before it's read when it would take more than about 512 MB, its text counted too (#1186).
- An upload is read in a process of its own, not the server's: one crafted to take a long time or a great deal of
  memory takes that process's, the server goes on answering everyone, and a file that needs more than 1.5 GB or 10
  minutes is refused, saying "This file needs more time or memory to read than this server allows" (#1186). A
  connected source's pull is read the same way, and so is an Apple Health export written again as it's uploaded
  (without what isn't kept), which is left as it came when it needs more: an 88 KB zip took the server up by
  810 MB, and a 1 MB one held every upload's finish for half a minute. Export everything's copy of one without its
  cycle records is written there too, and cut where that process is refused (a 4 MB file took the server's peak
  from 144 to 314 MB on each export); its time grows with the file (10 minutes and a second for each 100 KB), as it
  runs while the download is read, and at most one such process and one rewrite run per account, so a slow download
  never holds up that account's uploads. A tag or a record left out that runs past
  8 MB is refused there too (a 1.4 MB zip took 770 MB).
  What that process sends back is bounded too: an import holding any text over a million characters is refused,
  as is one whose records come to more than 64 MB (an ECG recording's samples aside: each comes back on its own,
  packed, and is kept packed in the server, so an export with thousands of recordings is read), and a JSON file's escaped characters are counted as
  wide as they are (a 552 KB zip took the server up by 1.1 GB). An export written again holds only other uploads
  to its own profile while it's written, not every account's.
  A PDF's reader is stopped with the process that started it, rather than reading on without its 30-second limit.
- A pharmacy fill whose supply was written as thousands of digits no longer makes its profile's records and FHIR
  export fail until the import is undone: a supply of more than 4 digits isn't read (#1186). Nor does a number
  written 1e999, which was kept as infinity: an import holding one is refused (#1186).
- `tools/anonymise.py` keeps nothing inside the tags of a note or attached document that holds HTML or XML (#1203): attributes, comments and inline pictures went into the copy as they were (a record number, a birth date, an email in a link), and an XML document attached as base64 (a C-CDA in a FHIR bundle) is now replaced as a document; with `--keep-notes` such notes lose their comments and pictures and the report names them. A `data:` address in a field named `url` (a FHIR photo or attachment) is emptied too, and an XML link (`href`) is cleaned; a note with no Latin letter (numbers alone, Cyrillic, Greek, CJK) is no longer copied as it is.
- `tools/anonymise.py` moves every date the same way, so its shift can't be read off the copy (#1203): dates in file and folder names and before a full stop (`Activity_20261128.csv`, "seen 20260914."), dates joined by underscores (`Nov_28_2026`, `2026_11_28`, `11_28_2026`), `28Nov2026`, dates after a full stop or inside a hyphenated name (`report.2026-11-28`, `lab-results-11-28-2026`), a date held as a JSON number under a date's key, Unix times under any key (an activity's `at` beside its moved day), a processing instruction's date and a DICOM UID; birth dates under keys of their own (`patientDob`, an XML `dob=`, a FHIR XML `birthDate`) are kept to the year while such fields with no date in them are cleaned as text, codes and values are no longer taken for Unix times, and numbers of seven digits or more before a full stop or comma are replaced. A date that runs on into a letter (`scan-2026-11-28T093012`, `report-2026-11-28a`) moves too, a year is never taken for an identifier at the head of a date, a birth field that holds a date and other words is cleaned as text, a birth date held as a JSON number (`19780623` or a Unix time) is kept to the year, later times in a JSON list move with the first, and more spellings move (`Visit-Summary-11.28.2026.csv`, `labs-20261128a`, `statement-Nov-2026`, `28/Nov/2026`, `28 Nov`). The guide says the shift hides exact dates from a casual reader only, and every report lists what no run can find, for you to look for in the copy.
- `tools/anonymise.py` leaves the activity log out of a copy of Sanguity's own Export everything and replaces the export's account names (`by`, `changed_by`, `actor`), IP addresses, short member and group numbers, policyholders and the names of relatives and of records requests (every word of a name field, lowercase ones too), moves the times entries were written (`at`, `changed`), and reads the emergency card's name and lines in settings.json (#1203); a JSON list is no longer taken for a format it knows, and the guide says plainly what the tool doesn't promise.

### Upgrade notes

From an install made before accounts:
- After updating, `docker compose logs app` shows a setup code; the account you create with it owns your
  existing records. `auth/htpasswd` and `auth/token.conf` are no longer used and can be deleted.
- The ports changed to 8730 and 8731. To keep the old ones, add `WEB_PORT=8080` and `RECEIVER_PORT=8081` to
  `.env`; otherwise update bookmarks, your reverse proxy and the upload address in the phone app, or watch data
  quietly stops arriving.

From an install that keeps records in `data.json` (before #103):
- Nothing to do. On the first start each `DATA_DIR/profiles/<id>/data.json` is loaded into the database
  (schema version 10), then deleted; a `data-before-v10.json` an earlier version kept beside it is deleted too
  (#934). A file that can't be read is left alone with a message in the log, and the app still starts.
- `corrections.json`'s `not_hospital_stays` are moved into the app's corrections once, at the first start.
- Milestones, from `corrections.json` and from the records' `data.json`, are moved into each profile's settings
  once, at the first start (#39). After that `corrections.json` isn't read and can be deleted; `build.py` no
  longer reads it. A `visitWorkouts` rule written before #43 keeps working as the regular expression it was.

From an install that matched lab names at an import's review before #546:
- Open Labs and ranges → Lab name matches once (the command palette finds it), as an admin: a match remembered then
  that today's rule wouldn't make is listed first as "To check" and isn't used until kept (#569): a review's is its
  profile's (#1097), for its owners and editors to keep or forget; one for every profile is under For every profile
  on this server (#1114), for an admin. Results already saved keep their series.

From an install with one watch receiver secret (before #46):
- Nothing to do for the phone that's already set up: `auth/watch_secret` keeps working as the first profile's
  secret until that profile makes its own on Sources → Phone and watch. With your own compose file or install
  template, give the app write access to `WATCH_DIR/keys` (`compose.yaml`, `compose.release.yaml` and the templates
  in `deploy/` mount it), or secrets made there can't reach the receiver.

From an install with connected sources (before #228):
- To offer immunizations, allergies, pharmacy fills and appointments, add their scopes to each source under
  Settings → Install → Connected sources (experimental) → Set up a source (the source says which kinds it leaves out;
  the walk-through lists the scopes) and their types in the app's registration at the vendor. Existing connections
  keep pulling what they did, and ask to sign in again only when someone turns a new kind on.

From an install whose connected sources pulled lab results (before #885):
- Nothing to do: on the first start after updating (schema version 40), the lab results each connection saved take
  their rows' records from what that source has sent (#899), and the log says how many. A connection disconnected
  by then kept nothing to give them from: its records take theirs from a connection to the same portal the profile
  has, or keep none. The lab results of a day a pull reads take theirs then too (#909): those of a connection to the
  same portal connected again, and those of an upload of the portal's own export, each row the one the portal sent.

From an install whose phone already sent blood glucose (before #181):
- Nothing to do: on its first start after updating, the receiver reads the glucose in the uploads it has archived in
  `raw/`, once, and writes the summary again. For a CGM in Health Auto Export, add an automation with blood glucose
  alone and no time grouping (Sources → Phone and watch); readings grouped into hours are left out.

From an install whose phone may have sent cycle records (before #183):
- Nothing to do: on its first start after updating, the receiver rewrites each upload archived in `raw/` without any
  menstrual cycle record, sexual activity or basal body temperature it holds, once, as cycle tracking starts off for
  every profile.

From an install with your own compose file or template (before #227):
- For backups to include the phone and watch data, the app needs the receiver's folder read-only: in `compose.yaml`
  add `- ${WATCH_DIR:-./watch-data}:/srv/watch-store:ro` and `SANGUITY_WATCH_STORE: /srv/watch-store` to the `app`
  service; in `compose.release.yaml` mount `- ${WATCH_DIR:-./watch-data}:/watch:ro` in place of the `/watch/public`
  line. Until then **Settings → Install → Backups** says the backups don't have it. Restoring now stops the receiver
  too (README, Backup and restore).

From an install whose profiles with a phone were deleted (before #588):
- The receiver deletes the phone data they left a week after it first starts with the updated app (#593), and its
  `before-restore-<time>/` folders 30 days after each restore. To keep one longer, copy it out of `WATCH_DIR` first,
  or raise Unclaimed data, kept (Settings → Install → General → Phone receiver) or What a restore replaced, kept
  (Settings → Install → Backups).

From an install that was ever restored from a backup (before #595):
- On its first start after updating, the app deletes each `DATA_DIR/before-restore-<time>/` folder made more than 30
  days ago. To keep one, copy it out of `DATA_DIR` before updating, or raise What a restore replaced, kept (Settings →
  Install → Backups) after.

From an install whose `.env` sets the server's settings (copied from `.env.example` before #999):
- Nothing to do: on the first start, each of the server's settings `.env` still sets is taken into the app once
  (#1158; Install activity and Settings → Install → General say which). From then on it's changed in Settings →
  Install, or with `python -m server.manage config set NAME VALUE`; a change to it in `.env` is ignored, with a warning
  in the app's log naming it, so take those lines out at your leisure (the new `.env.example` has none). The sign-in
  provider's fields, the notification token and the outbound proxy's password may stay in the environment on purpose,
  and then win, shown locked. On TrueNAS and Unraid, the Public Origins and Secure Cookie fields (marked legacy) are
  taken in once the same way, as are values under TrueNAS's Additional Environment Variables.

Moving an install from a git checkout to the published image: see [Upgrading to a release](README.md#upgrading-to-a-release).

[Unreleased]: https://github.com/sanguity/sanguity/compare/v0.4.2...dev
[0.4.2]: https://github.com/sanguity/sanguity/compare/v0.4.0...v0.4.2
[0.4.0]: https://github.com/sanguity/sanguity/compare/v0.3.7...v0.4.0
[0.3.7]: https://github.com/sanguity/sanguity/compare/v0.3.0...v0.3.7
[0.3.0]: https://github.com/sanguity/sanguity/compare/v0.2.1...v0.3.0
