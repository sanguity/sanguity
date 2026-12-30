# Anonymising an export before you share it

An importer is written from samples: the files a portal, insurer or app really produces. If yours doesn't import,
a sample of it is the most useful thing you can give, but it holds your health records, and an issue on GitHub is
public and stays online. So share only a copy with everything that points to you taken out.

`tools/anonymise.py` makes that copy. It changes names, identifiers, addresses, dates and notes, and keeps the
shape Sanguity reads (the folders, file names, field names, codes, units and values), so the copy still imports.
**It is a first pass, not a guarantee.** Free text in particular can't be cleaned reliably by a program: you must
look through the copy yourself before you share it. The checklist is [below](#before-you-share-check-the-copy).

## Making the copy

You need Python 3.12 or later, as for the rest of Sanguity. The tool is one file with no dependencies, so you can
download just [`tools/anonymise.py`](../tools/anonymise.py) instead of the whole repository. It never connects to
anything.

```sh
python3 anonymise.py ~/Downloads/MyChart.zip                  # writes MyChart-anonymised.zip beside it
python3 anonymise.py ~/Downloads/apple_health_export -o sample  # a folder gives a folder
python3 anonymise.py results.csv --jitter 10                   # one file gives one file; values moved too
```

Work on the export as you downloaded it; the original is never changed. A zip gives a zip, a folder a folder,
and one file one file. It then prints what it changed, what it left out, and what to look at before sharing:

```
Anonymised copy written to MyChart-anonymised.zip (41 files).
Changed:
  people's names: 23
  organisation names: 12
  identifiers: 58
  dates: 940
  ...
Look these over before you share the copy:
  - 6 piece(s) of free text were kept, cleaned of the names, numbers and dates the tool recognised. Read them:
    names it didn't recognise are still there. For example:
    test-results/..._test_results_raw.json: details.a1.results[0].orderMetadata.associatedDiagnoses[0]
It can't find these, wherever they are, so look for them yourself:
  - names, places, employers and events it didn't recognise as such, in any text the copy keeps
  ...
```

The report names what the tool knew it couldn't clean; it can't name what it missed. Read the copy as well.

| Option | What it does |
|---|---|
| `-o PATH` | Where to write the copy (default: beside the export, named `…-anonymised`). It must not exist yet. |
| `--jitter PERCENT` | Also moves lab results and vital signs by up to that many percent, keeping their decimals. Reference ranges stay as they are, so a High or Low flag may no longer match its value. Use it for a sample that may become a test fixture. |
| `--keep-notes` | Keeps notes, messages and letters (cleaned of the names, numbers and dates it found) instead of replacing them. Only when the importer needs what they say, and read every one. |
| `--keep-organisations` | Keeps the names of clinics, hospitals, labs and insurers, and their identifiers (organisation NPIs, the codes of their record systems). Useful when the sample is about one portal's quirks; it does say where you get care. In a bank or card statement it keeps only a payee with a care or business word in its name (Clinic, Pharmacy, Market, Inc), and keeps it whole, but for its numbers of four digits or more and any word that names a person elsewhere in the export: a person whose name is itself such a word ("ROSE CLINIC") would be kept too. Its words after "TO" or "*" ("PAYMENT TO IRIS CLINIC") are still replaced as a person's, and every other payee is replaced as a person's name, whoever was paid, so a shop named without such a word ("WALGREENS #12345") is replaced too. |
| `--seed TEXT` | Makes the run repeatable: the same export and seed give the same copy. Keep the seed to yourself: with it, someone can check a guess at the original. Without it, every run picks a new random key. |

## What it changes

| In the export | In the copy |
|---|---|
| **Names of people**: you, relatives, clinicians, staff | Made-up names, the same everywhere: "Dr. Rowan Ellis" in one file and "ELLIS, ROWAN" in another become the same made-up doctor. Titles and credentials (Dr., MD, RN) stay. In Apple Health, a phone's or watch's name ("Robin Ellis's Apple Watch", "iPhone de Robin") loses its owner's name, and a device's Bluetooth address and serial number are replaced. |
| **Names of clinics, hospitals, labs, insurers** | Their own words are made up and the kind of place kept: "Valley Reference Laboratory" becomes something like "Larchcliff Reference Laboratory". |
| **Identifiers**: record, member, claim, order and account numbers, SSNs, NPIs, resource ids | Made-up ones of the same shape (digits for digits, letters for letters, a short prefix such as `MRN` or `PX-` kept), the same wherever the original appears, so links between records still work. NPIs keep a valid check digit. Codes of fewer than four letters and digits (`e1`, `a2`) are kept: they number things within the export. |
| **Addresses, phone numbers, email addresses** | Made-up ones. State and country stay. |
| **Dates** | All moved back by the same random number of whole weeks (between six months and three years, the same for the whole run), so their order, the days between them, the weekday and the time of day stay right. Dates in every spelling it knows move, in the records, in free text and in file and folder names: `2026-03-02`, `20260302083000-0500`, `03/02/2026`, `02.03.2026`, both ends of `03/02/2026-12/31/2026`, `Mar 2, 2026`, `2 March 2026`, `02/Mar/2026`, `March 2026`, `Mar-2026`, `March 2`, `2 March`, `2026_03_02`, `03_02_2026`, `Mar_02_2026`, `Mar/02/2026`, `2026-Mar-02`, `2Mar2026`, `labs-03-02-2026`, `My_Chart-03-02-2026`, `Visit-Summary-03.02.2026`, `scan-02.Mar.2026`, `labs-20260302a`, `report.2026-03-02`, `Report_20260302.pdf`, and a date held as a JSON number under a date's key (`"date": 20260302`). Unix times (`1772409600`, in seconds or milliseconds) move too: under any key in JSON but a size, an amount, a value or a code, and in a list as its first item (`[time, value]`), with any later number in the list within about 400 days of it (`[start, end]`, a run of sample times). A DICOM study's or series' UID, which often holds the day it was made, is replaced. |
| **Birth dates** | 1 January of the (moved) year. The same birth date written elsewhere becomes the same. A birth date held as a Unix time (seconds or milliseconds) under a key that names it (`dob`, `birthDate`, `birthTime`, `birth`, `birthTs`, `birthMs`) is too, except one within about 115 days of 1 January 1970 in seconds, or from 29 November 1969 to 21 January 1970 in milliseconds (which reads as seconds), which is kept as it is. A placeholder outside 1880 to 2100 (.NET's empty date, 0001-01-01) is kept. |
| **Notes and messages**: message bodies and subjects, letters, comments, clinical notes, narrative paragraphs in C-CDA, impressions and conclusions | "Text removed." A note that holds markup (HTML or XML) keeps none of it: the attributes, comments and pictures inside its tags hold as much as its text, so only a note that is one element keeps that element (a FHIR narrative is still `<div xmlns="http://www.w3.org/1999/xhtml">Text removed.</div>`). Text files and web pages in the export (`.txt`, `.html`) are replaced the same way, except a `.txt` that holds a table (separated by tabs, semicolons or pipes, or commas under a header of three or more columns), which is read as one. |
| **Documents**: PDFs, pictures, scans; documents embedded as base64, XML ones too (a C-CDA attached to a FHIR DocumentReference); pictures inside a page or a field (`data:` addresses) | A placeholder of the same type: a one-page PDF saying "Document removed by anonymise.py", a one-pixel image, an XML file that says the same. An embedded XML document isn't cleaned like a C-CDA file in the export: it is replaced whole. A `data:` address becomes an empty one (`data:,`). Other document types (Word, TIFF, HEIC...) become empty files. The file names stay (cleaned), so the records that link to them still do. |
| **Workout routes** (`.gpx` and other location tracks) | Left out: they show where you live and go. |
| **Accounts and IP addresses**: who wrote or changed an entry (`by`, `changed_by`, `actor`), an `ip` field, an IPv4 address in text | Made-up account names, the same everywhere (and in free text once found), and made-up addresses from the ranges kept for documentation (`192.0.2.x`, `2001:db8::`). |
| **Sanguity's own export** | Each part has a rule, listed [below](#sanguitys-own-export-a-rule-for-every-part). Its activity log (`activity.json`: who opened the profile, when and from where) is left out. Times an entry was written or changed (`at`, `changed`) move with the dates; member and group numbers on insurance plans (even short ones, `482915`, `ABC-12-345`) and the policyholder are replaced; the emergency card's name is a person's and its typed lines are notes. |
| **Comments inside XML files** | Left out. |
| **File and folder names** | Changed the same way as the contents, so a path in a record still points to its file. |

It keeps everything an importer works from: the folder layout, field names and XML tags, codes (LOINC, SNOMED,
CPT, ICD-10, RxNorm), test, medication and diagnosis names, units, values (unless `--jitter`), reference ranges,
flags, claim amounts and time-zone offsets. Formats it knows in detail: C-CDA (any portal), FHIR (bundles, single
resources, NDJSON, Apple Health's clinical records), Apple Health's `export.xml` and its ECG files (`electrocardiograms/`:
the name and birth date at the top of each replaced, the recording kept), Epic MyChart and CareSpace exports,
lab and claims CSV, insurers' claims JSON, Sanguity's own export, and bank and card statements in OFX or QFX (both
the older kind, whose tags aren't closed, and XML): payees as people's names (every word, however short, in any
script), unless they have a care or business word (Clinic, Pharmacy, Market, Inc), when their own words are replaced,
however short, but their words after "TO" or "*" still as a person's ("PAYMENT TO IRIS CLINIC"); the words a payee
starts with to say how the money moved ("POS DEBIT", "ONLINE TRANSFER TO", "CHECK 1042 TO") are kept, but the same
word later on ("JOHN BANK", "EDDIE MONEY") is replaced as a name; every number of four digits or more in a payee (a
check, store or ZIP code) is replaced in the payee only, so the same number elsewhere, in an amount or a year, is
kept; one that is an identifier too, as a check number is, is replaced as that identifier is everywhere, so "CHECK
1042" still matches its check; a number of three digits or fewer ("#42") stays; the bank's name as an
organisation's; account, routing, transaction and check numbers as identifiers (digits stay digits, and a card's
`XXXX` mask stays), memos as notes, and every date moved, its time and zone kept. A digit, `#`, `&` or a long line
doesn't make a payee a business: a check, transfer or Zelle line has those whoever is paid; nor does a word that is
also a person's name (Cross, Blue, Senior, Family, St, Home). QIF files from Quicken, a bank's or card's website or
another money app too: their headers and record ends kept, payees as in OFX, memos as notes, a check's address lines
as an address, account names with their kind words kept (Checking, Savings, Card, Visa, HSA) and their other words and
numbers replaced, the same in a transfer's `[account]`, check numbers as identifiers, categories as free text, and
every date moved and written the way it was (`1/ 2'26` stays in that form). A file whose dates could be read month
first or day first is moved as the run's other dates say, else month first, so the copy may no longer be ambiguous.
Other JSON, XML, CSV and text it cleans by the same general rules, and says so in the report.

### Sanguity's own export: a rule for every part

The parts Sanguity writes besides the records (the journal, medications, Costs, family history, insurance, follow-ups,
records requests, appeals, visit prep, and the documents' catalogue, tags and rules in `data.json`, and `settings.json`)
are cleaned field by field, by the rules in `OWN` and `SETTINGS_RULES` at the top of `tools/anonymise.py`:

| Rule | What the copy keeps |
|---|---|
| `keep` | A number, a switch, a choice from a fixed list: as it is. |
| `date` | A day, a time of day or a Unix time: moved with every other date. |
| `account` | The name of an account on the install: a made-up one, the same everywhere. |
| `person`, `org`, `either` | A name (`either`: a person's or an organisation's, such as a document's From): every word replaced. |
| `label` | Words someone chose: a tag's name, a symptom group, a rule's words, a milestone, a nickname. Each word is replaced by one made-up word, the same word the same way everywhere, so a rule and a tag still fit together. |
| `pattern` | A pattern someone wrote (a visit-workout rule's match): its words are replaced as a `label`'s are, its escapes such as `\b` and `\d` and its flags such as `(?i)` stay, so it still works as a pattern. |
| `note` | What someone wrote about the person: a visit prep question or answer, a follow-up, a note, where a document is kept. "Text removed." |
| `term` | The name of a medicine, a symptom or a record: kept, cleaned like any free text, and listed in the report when it is long. |
| `ref`, `id`, `phone`, `path` | A key naming a record or document, an identifier, a phone number, a file's name: changed as they are wherever else they appear. |
| `general` | The rules for imported records (corrections to them). |

A field with no rule (one a newer version of Sanguity adds) has its words removed, its numbers kept, and the report
names it under "Look these over". Files an export holds:

| File | What becomes of it |
|---|---|
| `data.json` | The parts above by their rules; the records by the general rules. |
| `settings.json` | Each setting by its rule, and the units its maker sees as they are; the emergency card and the person's details by the general rules. |
| `README.txt` | "Text removed." (it names the profile and who exported it). |
| `activity.json` | Left out. |
| `prep/only-me.json` | Left out: it holds one person's own private questions and notes for visits. |
| `watch/daily.json`, `watch/ecg/*.json`, `cycle/cycle.json` | The general rules. |
| `documents/*`, `journal/photos/*`, `insurance/*` | Placeholders of the same type (HTML records: cleaned as text). |
| `uploads/*` | Each file by its own kind, as any export. |

`tests/test_anonymise.py` fails when the export gains a section, a field, a setting or a file this table and the rules
have nothing for.

### People and organisations: how it finds them

A name is replaced where the format says it is one (a patient's or a provider's name field, a C-CDA `<name>`, a
FHIR HumanName or Reference), after a title ("Dr.", "Mrs.", "Dear"), before a credential ("MD", "RN"), after a
label ("Patient:", "Name:", "Ordered by:"), and before words such as Clinic, Hospital or Oncology. Once found, the
same word is replaced everywhere in the export, including file names and free text, before 's and inside a longer
name (a folder `Robin1`, a file `RobinEllis_CCD.xml`).

**NPIs.** A clinician's NPI identifies a person, so it is always replaced. An organisation's NPI is public, but
like the organisation's name it says where you get care, so it is replaced too, unless you pass
`--keep-organisations`, which keeps organisations' names and identifiers together.

## What it doesn't catch

Be clear about the limits: they are why the checklist below matters.

**What it doesn't promise.** It doesn't promise that nobody can tell the copy is yours: it replaces what it
recognises, where it looks, and nothing else. It doesn't promise that every date is hidden (the shift can be
undone, below), that free text it keeps is clean, or that a file in a format it doesn't know, or a part of a file
it can't read, holds nothing of yours: the report lists those, and what it left out, and you check the rest.

- **Free text is the weak spot.** A name mentioned only in passing ("my sister Ana drove me home", "saw Kim at the
  front desk") isn't recognised, nor is a place, an employer, a school or a rare event. That is why notes are
  replaced by default. Text it keeps (table cells in a C-CDA, short descriptions, and everything with
  `--keep-notes`) is listed in the report: read each one. In a spreadsheet (CSV), a column whose heading doesn't say
  what it holds (a Description, a Category, a Memo) and every line above the heading row are kept as written, cleaned
  only of the names, numbers and dates found elsewhere, and the report names each one: a payee named only in a
  description is still there. Columns headed as a person's (Patient, Provider, Card Member, Payee, Paid to, For,
  Family Member, Seen By, and the like) are replaced. With `--keep-notes`, a note in HTML or XML loses its
  comments and pictures, but its tags and attributes (a `title`, a `<meta>`, a link's address) are only cleaned like
  free text; the report names those notes.
- **Numbers without a label.** Numbers of seven digits or more, and anything shaped like an SSN, a phone number or
  a code of letters and four or more digits, are replaced; so is a number after "MRN", "ID", "Member", "Account" and
  the like, or in a C-CDA table's column headed so. A bare four- to six-digit number in a sentence is kept, unless the same number appears as an
  identifier somewhere else in the export.
- **IPv6 addresses** in free text are kept (one in a field named `ip` or the like is replaced).
- **Dates it can't read**: "the 3rd", "last Tuesday", "two weeks ago", a year on its own ("since 2010" in a
  sentence), month names in other languages ("23. Juni 1978", "14 septembre"), a date run into other digits, a date
  right after a number and a hyphen (the end of `3/2-3/9/2026`, `Labs_v2-03-02-2026`), six digits
  with no separators (`Statement_030226.csv`), a year and month in digits alone (`2026-03`, `202603`) or after a slash (`Mar/2026`), a date
  held as a number under a key that doesn't say it is a date (`"x": 20260302`), a two-digit year after a dot or a
  hyphen (`02.03.26`, `03-02-26`: as often a dose or a page range), a month and day in lower case (`mar 2`, like
  "may 5"), and a day and month with no year in text other than a day, a space and a month written as a month
  (`2 Mar` and `2nd March` move; `2/Mar`, `2-Mar`, `2 mar`, `2 MAR` and `2 May` are kept, as they are as often a
  dose, a result or "may" in instructions; a field that holds only `2-Mar`, as Excel shows a date typed without a
  year, moves, and `2_Mar` there is counted in the report), a Unix time in a JSON list that doesn't start with
  one (`["deep", start, end]`) or used as a key, and a later number in a JSON list that is a time more than about
  400 days from the list's first.
  Dates that look like dates but aren't real ones (31 April) are kept and counted in the report.
- **The shift hides exact dates from a casual reader only.** There are 131 possible shifts, all whole weeks, and
  weekdays and the gaps between dates are kept, so the dates are still near the real ones (the copy's newest date
  is some months before the day it was made). One real date left anywhere beside its moved twin (a date it couldn't
  read, a date you know from the issue itself) gives the shift away, and with it every date in the copy, a birth
  date only to its year. Search the copy for the dates you know.
- **Ages** stay about right, since birth dates are kept to the year. An age over 89, or any age stated in a note,
  can still narrow down who you are.
- **The records themselves.** A rare diagnosis, an unusual treatment, exact times of day, or the values in a long
  series of results can identify someone together with other facts. Keep the sample small, and use `--jitter`.
- **Web addresses** are kept: a link can name your clinic's portal or carry an id in it. (The one exception is the
  server address of each Health Records entry in an Apple Health export, which is replaced with its health system's name.)
- **PDFs and scans** aren't cleaned, only replaced. An export that is only PDFs (a lab report, say) is refused:
  describe it in the issue instead (the lab, the layout, the column headings), or type a few made-up rows in the
  same layout.
- **Formats it doesn't know** are cleaned by its general rules only; the report names those files.

## Before you share: check the copy

1. **Read the report**, and open every file it lists under "Look these over" and everything it says it can't find.
2. **Read the copy itself**, a file of each kind at least, and every note or description it kept: the report lists
   what the tool knew it couldn't clean, not what it missed.
3. **Search the copy** for what points to you: your surname and first name, family members' names, your date of
   birth written several ways (`1980-04-02`, `04/02/1980`, `19800402`, `April 2, 1980`), your street and town,
   phone number, email, and your record and member numbers. On macOS or Linux, unzip the copy and run
   `grep -ri "surname" MyChart-anonymised/`; on Windows, `findstr /s /i "surname" *` in its folder. Search a zip
   inside the copy too (Epic puts its visit records in one).
4. **Look at the file and folder names.**
5. **Keep it small.** Delete files the issue doesn't need: a few records of each kind (a lab panel, a visit, a
   claim, a document) show the format as well as years of them do.
6. **If you're not sure it's clean, don't attach it.** Describe the files instead, as the
   [issue form](https://github.com/sanguity/sanguity/issues/new?template=portal-export.yml) asks, and a
   maintainer will say what they need.

## What it refuses

It treats the export as hostile, like Sanguity's own import does, and refuses rather than guesses:

- a zip with a path outside itself (`../`, an absolute path), a symbolic link, a password, names that clash, more
  than 20,000 files, more than 16 GB unpacked, a member that unpacks to far more than its size (a zip bomb), or zips
  nested more than three deep;
- an XML file that declares entities (it is left out of the copy, and named in the report);
- an export with nothing it can clean: only PDFs, spreadsheets (`.xlsx`: save it as CSV first), Word files or
  pictures; other archives (`.tar`, `.7z`, `.rar`: unpack them first).

It also won't write over anything: the output path must not exist, and can't be inside the export.

## For maintainers: from a sample to a fixture

A sample shared in an issue is still derived from someone's real records, and
[fixtures must be fictional](../CONTRIBUTING.md#rules-this-project-keeps). Before one goes into
`tests/fixtures/importers/<NAME>/`, check it again as above, cut it down to what the tests need, and change the
values too (`--jitter`, or by hand), so nothing in it is a real measurement of a real person. Then follow
[docs/importers.md](importers.md#fixtures-and-tests).

`tests/test_anonymise.py` runs the tool over every importer fixture and checks that the copy imports with the same
records, that none of the fixtures' names, identifiers or original dates are left, and that unsafe zips and files
are refused. When you add an importer, its fixture is covered without changes; if the copy of it doesn't import the
same, teach the tool the new format's fields.
