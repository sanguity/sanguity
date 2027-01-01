# Writing an importer

An importer reads one kind of health-record export (a portal download, a C-CDA document, a FHIR bundle, a CSV,
an Apple Health export...) and turns it into the records Sanguity shows. Each importer is **one Python file** in
`server/importers/`, plus **a test fixture**. Nothing else needs to change: the registry finds the file, and the
tests find the fixture.

[`server/importers/sanguity.py`](../server/importers/sanguity.py) is the smallest working importer (it reads
Sanguity's own data.json and exports). Copy it to start.

## The contract

```python
# server/importers/myportal.py
NAME = "myportal"              # short id: lower-case letters, digits and dashes, unique among the importers
LABEL = "MyPortal export"      # shown to whoever is importing

def detect(files) -> float:    # 0.0 = not this format ... 1.0 = certain
    ...

def parse(files) -> dict:      # {"data": {...}, "warnings": ["...", ...]}
    ...
```

`NAME` matches `^[a-z][a-z0-9-]*$` (`"csv"`, `"apple-health"`) and names your importer everywhere: in source
keys, in the fixture folder, in `get(name)`. The file name is free (`csv_labs.py` can have `NAME = "csv"`). Two
modules with the same `NAME` are both left out, and the error is logged.

`CHOOSES = "firefly"` (optional): the importer's rows are chosen from (#1164). `parse(files, choose=None, hints=())`
returns, beside `data`, `"choices"` (what the review offers: `server/importers/_payments.py`); with no choice it
returns no payments, and with one only the chosen rows, plus `"choice"` (what was applied, read and kept). The value
is the format's key in the profile's remembered choices. `ACCOUNT_LOOKUPS = True` (optional, with `CHOOSES`): `parse`
also takes `account_key`, the profile's key for its accounts' lookups (64 hex characters), given only to such an
importer; without one it offers no accounts. `ALL_FIRST = True` (optional, with `CHOOSES`): a first read with no
choice is given `{}` and keeps every row; the review offers to choose. The payments spreadsheet has it: a hand-made
file is all care. `REMEMBERS = (keys)` (optional, with `CHOOSES`): only these keys of a confirmed choice are
remembered, each over the one remembered before for the format, and an emptied list forgets its key; without it the
whole choice is remembered. A file is read with only those keys of the remembered choice, however the setting was
written. QIF remembers its categories and its words, never a file ticked as all care or how its dates read; the
payments spreadsheet its categories and words, never "Every row is care".

`ASKS_DATES = True` (optional, #2032; the lab, claims and payments spreadsheets): `parse` also takes `dates`, `{file:
{separator: "month first" | "day first"}}` chosen in the review, and `prefer`, the uploader's date format as one of those
words, and returns `"dates"`, `{file: {separator: {"sample", "items", "n", "as", "chosen"}}}`, a question for each
separator (`/`, `-`, `.`) of a file whose numeric dates nothing in it settles (`csv_labs.read_dates`). A choice holds for
that file and separator only, and is dropped when the file's dates are then read from another column. Without one,
dotted dates read day first, the others as `prefer` says, else slashes month first and dashes day first, and the review's
note stays. The rows' source keys hold the date, so the same file read the other way adds them again: undo the first
import first.

`reads(files) -> set` (optional, #1671): the paths `parse` reads of the upload, plus, for an export, what it leaves
beside them. An upload is read by one importer; what was chosen (a zip, a loose file, a dropped export's folder) that
it read nothing of, and that some importer would read by itself, is named to the person (`importers.unread`). Without
`reads`, a thing is this format's when `detect` finds it to be. An importer whose `parse` takes files its `detect`
scores 0, or reads only one file of its kind, needs it. `exports(files) -> {root: set}` (optional): each export of this
format at any depth, with its own files (`common.under`); each is one thing where a folder was dropped. A thing whose own
importer would refuse it (its `reads` of the thing alone is empty: a claims spreadsheet without a column it needs) is
named without the advice to add it by itself. A `parse` that leaves out one of several files warns with
`common.NotRead(text, file, why=True)`, `why` where the text says why: the file then counts as not read, whatever `reads`
says. The first five such notes are shown open where the file is this format's or can't be read by itself either;
the others are among the closed notes, or dropped where the file only needs to be added by itself.

`parse` also says which files it read, as it reads them (the phone app names the others, and leaves the pictures and
papers among them out of an export, by this alone): `common.took(path)` for each file it took something from, whatever
`detect` or `reads` make of it; `common.told(path, words)` for one it couldn't read, `words` the warning that says so
(`NotRead` with `why` says the same); `common.passed_over(*paths)` for what's always around an export and holds nothing
it reads; `common.unsure(*paths)` for files of which one may be what a record names. A document a record links counts
as read. Of an importer that calls none of these, nothing is said to be unread.

`refusal(files)` (optional, #1383): for an upload no importer recognises, why this format can't read it, in plain
words, when the files are its kind; else `None`. The first importer by `NAME` that answers is named for the job and
its words are the job's failure, instead of the list of formats. `csv_labs` has one: an upload of spreadsheets alone
(`.csv`, `.tsv`, `.txt`, hidden files aside) is refused saying which of the date, test and value columns each lacks,
and the columns it has. It's asked only once their columns can't be matched by hand: `csv_labs.sniff(files)` finds each
file's header row (at least three columns, with a result under it), the job waits for the profile's choice or takes
the one remembered for exactly that header row (`server/csvmap.py`), and `parse(files, mapping, header_rows)` reads
each file with that row or not at all. At most ten different header rows are matched in one upload. Every row that
doesn't become a result is in `parse`'s warnings.

### `files`

What was uploaded, unpacked: a dict of **relative POSIX path inside the upload → absolute path on disk**.

```python
{"export/data.json": "/data/uploads/41/export/data.json",
 "export/documents/3/report.pdf": "/data/uploads/41/export/documents/3/report.pdf"}
```

Paths use `/` on every system and never start with `/` or contain `..`. Look files up by the key and open
them by the value, with `common.opened(value)` (`common.opened(value, "r", "utf-8-sig")` for text), never `open()`: in
the phone app the value is a `common.Handed`, a span of a file that's already open, and there's no path to open.
`common.file_size` and `common.is_file` stand in for `os.path`'s, and `zipfile.ZipFile` takes what `opened` gives. A
span that can't be read raises `common.Unreadable`, which isn't an `OSError`: let it through, so the import stops.
`tests/test_handed.py` fails for an importer that opens a path itself. Never open anything that isn't in `files`.
`server.importers.files_in(folder)` builds the dict for a folder, which is handy in tests and when trying an importer
by hand.

### `detect(files)`

Returns how sure you are that this upload is your format, from 0.0 to 1.0. It runs for every importer on every
upload, so it must be quick:

- read only what you need: file names first, then the first few KB of a likely file. Never parse a whole file
  here, and never read files you don't need;
- return 0.0 the moment it's clearly not yours;
- don't raise. A detect that raises scores 0.0 (and is logged), but a quiet 0.0 is better.

Rough scale, so that scores from different importers compare fairly:

| Score | Means | Example |
|---|---|---|
| 1.0 | A signature only your format has | A README that names the exporting tool; a namespace plus a document type id |
| 0.8 to 0.9 | The structure is clearly yours | The expected top-level keys or root element |
| 0.4 to 0.6 | Plausible, but other formats look similar | A CSV whose header has a date column and a value column |
| below 0.2 | Not a match | |

The registry picks the highest score at or above `THRESHOLD` (0.2). If every importer returns 0 (or less than
the threshold), nothing matched: an importer's `refusal` may still say why (spreadsheets alone get the lab
spreadsheet's words, #1383); otherwise the person is told which formats Sanguity can read. On a tie the importer
whose `NAME` sorts first wins, and a warning says which other formats the files also looked like. (One
exception, `own`: an Export everything zip that holds another format's upload is read by the `sanguity` importer, #2042.) So if your
format is a more specific case of another's (a portal's CSV variant, say), score a little higher than the general
one when you see what makes it specific.

### `parse(files)`

Returns `{"data": <records>, "warnings": [str, ...]}`.

- **`data`** is the shape build.py writes to data.json and the app loads (below).
- **`warnings`** are short sentences for the person importing: what was skipped and why, such as "3 results had no
  date and were left out." Don't list every item; count them. An empty list is fine.
- Call **`common.whose(name, birth_date)`** for each person the file says its records are about, as the file writes
  them. The import's review says who they are, and plainly where they differ from the profile's or name two people;
  nothing of it is saved, so don't put it in the records or a warning.
- Leave out a result or report its source marks as cancelled, withdrawn or entered in error, and say how many
  (`common.withdrawn_said`).
- For input you can't read at all, **raise `ValueError`** with a plain-language message, such as "This file isn't
  a FHIR bundle: it has no "resourceType"." It's shown as it is, so don't put stack traces, file-system paths
  outside the upload, or record contents in it.
- Anything else you raise is a bug: the import fails with a generic error and the traceback goes to the log.

`server.importers.run(files)` picks the importer, calls `parse`, checks the result with `check()` and refuses
records the app couldn't load, so a mistake in an importer doesn't reach anyone's profile.
It refuses a field that holds another kind of value than the app reads there (`t` text, `ver` an object, a lab day's
`ids` a list, a row's unit text, a point's time a date ...), naming the field; a field left out or `None` is fine, and one the
app doesn't know is left alone. The kinds are one table, `server/kinds.py`: a new field the app reads goes in there. What the
app works out itself isn't kept from a file.

## The records (`data`)

The same object build.py and `demo/generate.py` write as data.json. Required keys: `events`, `details`, `labs`,
`costs` (empty is fine). Optional: `upcoming`, `problems`, `familyHistory`, `milestones`, `clinicWeights`, `outOfPocket`, `watch`. Run
`python3 -I demo/generate.py /tmp/demo` and look at `/tmp/demo/data.json` for a full, fictional example.

### `events`: the timeline

```json
{"id": 12, "t": "2026-03-02T08:30:00-06:00", "k": "visit", "title": "Follow-up visit",
 "sub": "Dr. Avery Lin · Riverbend Cancer Center", "end": "2026-03-02T09:10:00-06:00", "abn": 1, "hidden": 1, "src": "RCC"}
```

| Field | |
|---|---|
| `id` | A number unique within this import. `details` and `costs` refer to it. |
| `t` | When, as ISO 8601. Keep the source's offset when it has one; a bare date becomes noon (`common.iso`). |
| `k` | Kind: `lab` (one draw: a day's results), `labitem` (one result in it, with `hidden: 1`), `imaging`, `study`, `procedure`, `immunization` (a vaccine given, #179), `visit`, `stay` (hospital stay), `med`, `document`, `letter`, `message`, `appt_msg`, `auto_msg`, `claim`, `rx` (pharmacy fill). |
| `title`, `sub` | The line shown, and the smaller one under it (who, where, the source). |
| `end` | Optional end time, for visits, stays and conversations that span time. |
| `abn` | Optional count of abnormal results, which marks the event. |
| `hidden` | `1` for events shown only through another (a `labitem` through its `lab` day). |
| `src` | Optional short tag of the source, also used on lab points. |
| `key` | Optional stable source id, such as `"fhir:Observation/abc123"`: see [Source keys](#source-keys). |

### `details`: what opens when you click an event

An object keyed by event id (as a string in JSON). The records page loads an event's details when it's opened
(#217), so what it should list, count or search without opening one belongs in the event (`title`, `sub`, `abn`); a
lab day's `ids` are the exception, sent with the records. (A lab day's out-of-range count is worked out from its
results in `labs` by the one flag rule, #782; its `abn` counts only where none of its results is a number.) Each has a `type`:

| `type` | Fields |
|---|---|
| `file` | **A document.** `url`: its path **inside the upload** (a key of `files`, optionally with `#page=2`); `ext`: `pdf`, `png`, `html`, ...; optionally `docType`, the document type its source named (a LOINC code; the FHIR importer's, #1401), which gives the Documents page its Kind for four types (`documents.DOC_TYPES`: lab report, referral, prescription, form) |
| `result` | `order`, `name`, `collected`, `resulted`, `provider`, `status`, `specimen`, `lab`, `dx` (list), `rows` (`[name, value, unit, range, flag]`), `report` (`[part, text, isHtml]`), `comments`; optionally `keys`, each row's own source record's key (#885: the FHIR importer's, each row's Observation, its labitem keyed by a report or by a day), so a record sent again is found by it, never by a key every source's results of that day have. The server adds `series` when it puts the records together, never an importer: each row's lab series by name, or `null` (#782, `records._row_series`), so the page reads a row's flag from that result as Labs shows it |
| `labday` | `ids`: the `labitem` events of that draw |
| `visit` | `who`, `where`, `dx`, `procs` (list), `note`, `src` |
| `stay` | `admit`, `discharge`, `where`, `how` (where the dates came from) |
| `med` | `instructions`, `status`, `src`; when the record says: `end` (when it stopped), `prescriber`, `rxnorm` (its RxNorm code). The medication timeline (#50, `server/medications.py`) lays each medication's listings out as spans from these. On an `rx` event (a pharmacy fill with no claim, such as a FHIR MedicationDispense, #179) also `pharmacy`, `daysSupply` (a number) and `quantity` |
| `immunization` | **A vaccine given** (#179): `vaccine`, `src`, and what the record gives of `code` and `system` (`"CVX"` where it's a CVX code), `dose` (the dose number as recorded: `"2"`, or `"2 of 3"` with the series' doses), `amount` (`"0.5 mL"`), `route`, `site`, `lot`, `manufacturer`, `performer` (who gave it), `where`, `status`, `reason`, `note`. Build it with `common.immunization(vaccine, src, **fields)`, which gives the title, the sub line and this detail, so every source's look the same |
| `conversation` | `subject`, `messages`: `[{"t", "from", "body", "att"}]` |
| `letter` | `html` |
| `claim` | `insurer`, `kind` (`Medical`/`Pharmacy`), `provider`, `claimId`, `billed`, `paid`, `owe`, `status`, `lines`, `visit` |

Point `url` at the file as it sits in the upload; the app stores the documents with the records and rewrites the
links. A document the export mentions but didn't include gets `"url": null` and a warning.

### `labs`: series for the Labs charts

```json
{"name": "Hemoglobin", "unit": "g/dL", "panel": "CBC", "n": 2, "loinc": "718-7",
 "pts": [["2026-03-02T08:30:00", 11.2, 12, 16, "L", "11.2"], ["2026-04-01T08:00:00", 12.4, 12, 16, "", "12.4", "RCC"]],
 "txt": [["2026-03-02T08:30:00", "No growth"]]}
```

`pts` are `[time, number, low, high, flag ("H", "L", "A", twice where the report says critical, or ""), value as reported, optional source tag, optional
edge]`, sorted by time; `n` is how many. Work the flag out with `common.kept_flag(printed, value, low, high,
comparator, edge)`: `common.report_flag`, the one rule every importer uses (#817), with `"HH"`, `"LL"` or `"AA"` where
the report says critical: "H" or "L" as printed; a flag the report prints without
saying which way ("A", "AA", "Abnormal", "Critical", or a "Yes" in an "Abnormal" column, #835) placed by the range
(`common.range_flag`), and kept as `"A"` where the range doesn't place it, a report's own flag first (#752); none
printed (or "N", "Normal", "No"), the range's. `common.flag_code(printed)` gives the same flag as HL7's interpretation
code, as the FHIR export writes it. HL7's POS (positive) and DET (detected) set no flag: on a result with no value of
its own they are its text, "Positive" or "Detected" (`common.interpretation_text`, #842). A flag stored before this
rule, as its report printed it (an older import's "N", ">", "HH", "Normal"), is read by the same rule wherever it's
shown, the page's and the server's alike
(`server/ranges.py read_flag`, `www/js/ranges.js readFlag`, #839), so it reads as a new import of it would; nothing
stored is changed. The edge is for a one-sided range whose limit leaves its edge out, as printed: `"<"` for `"<5"` (5 is above it), `">"` for
`">60"` (60 is below it); leave it off (or `""`) for a range that keeps it (`"<=5"`, `"< OR = 5"`, `">=60"`) or one
with a low and a high, and put `null` in the tag's place when there's no tag. `common.range_edge(printed, low, high)`
works it out, and the flag rule honours it (#780); a range given as text ("<5", "<=5", "=>60", "< OR = 5", "less than
or equal to 5", "3.5-5.1 mmol/L", "5,0 - 10,0") is read by `common.range_text(text, decimal_comma, whole)`, the one
parser of a range as text, every importer's, Type them in's and the FHIR export's: `(low, high, edge)` (#827, #850).
Pass `decimal_comma` where the file says whether it writes decimal commas (a spreadsheet's: `"1,250"` is 1.25 with
them, 1250 without); left out, a comma that can't be a thousands separator is a decimal one (`"3,5"`, `"0,500"`) and
one that can (`"1,250"`) isn't read, as in a spreadsheet with tabs or semicolons whose other numbers don't settle it
(`csv_labs`, which says so). Where a file writes decimal commas, a point before three digits groups thousands (`"1.250"`
is 1250) and one that can't (`"0.500"`) isn't read. A spreadsheet's marks are taken from its values and, apart, from its
ranges and low and high limits: a decimal point in either makes `"1.250"` 1.25; with decimal commas alone, it is 1250
only in the kind that shows a comma itself, else it isn't read (`common.POINTS_UNSETTLED`). A comma-delimited
spreadsheet shows decimal commas by quoted values such as `"4,5"` (beside a value like `4.2` its commas still group
thousands, #859); unless a value is like `"0,500"` (three decimals after a leading 0), its `"1,250"`, `"250,000"` or
`"5,125"` isn't read either (`common.COMMAS_UNSETTLED`). No thousands follow a leading 0 (#859): where a file's commas
group thousands, `"0,500"` isn't read, and the CSV importer keeps it as printed and says so in the upload's warnings.
`whole=True`
reads a cell that is the range and nothing else (a PDF report's); a layout's cell holding a range and a unit is split
by `common.range_part`. Don't write a parser of your own. A value's number is read the same way, by
`common.value_number(value, decimal_comma)`: a number given as one (a JSON number) as it is, a value as printed
("4.2", "4,5", "0,500", "1.2E-3", a bound's "<0.5", "=<5", "≥ 60", its comparator by `common.comparator`) by
`common.number_text`, the one reader of a number, which every range's numbers go through too; a number inside other
text ("72 bpm", "30 tablets") is found by `common.NUMBER` and read by `number_text` (#870). Scientific notation is
read everywhere ("5.0E3-1.0E4", "1.2E-3"). Don't write a reader of your own: `tests/test_importers.py`
`test_numbers_read_in_one_place` lists every `float()` in the importers, the FHIR export and the server's readers of a
result's value as stored (`crossmatch.py`, `preview.py`, #874), and why it isn't one. The page reads a value as printed
the same way, by `www/js/ranges.js` `valueRead` (#874: units.js and the drawer's rows read "=<5" and "> OR = 60" by
patterns of their own); `tests/test_ranges.py` `test_numbers_read_in_one_place_on_the_page` lists any other. It
doesn't know a file's decimal mark, so a drawer row is converted into another unit only as its import read it (#886:
`units.js` `applyUnitsToRows`, by its result's number and the range its import read), and a value its import kept as
text, or a range it left unread ("0,500" where a file's commas group thousands), stays as printed.
A FHIR `Quantity` with a comparator is a value given as a bound, its number kept with it. `txt` holds results that
aren't numbers. Name series with
`common.series_name(name, loinc)` so the same test from two sources lands on one chart: `lab-aliases.json`'s name
when it knows the lab, else the source's own. A lab whose code the list doesn't list is never named by a name the list
gives another code: it is that lab's name told apart by its code, one name for every spelling ("Creatinine (LOINC
2161-8)": a urine creatinine is not the blood one, 2160-0, #1954). Add a LOINC code when you have one. A series may
carry a `key` too, such as `"loinc:718-7"` (see below).

### Source keys

Events and lab series may carry `"key"`: a string that names the record in the source. A later import of the same
source can then update records in place instead of adding them again, and the import preview can spot duplicates.
It's optional, but give one whenever you can.

- **Stable.** Parsing the same source data again gives the same key (corrections made in the app find their event
  by it, so a key that changes loses them), whatever else is in the upload and in
  whatever order it comes. Never use random values, counters or the input's order.
- **Unique** within one importer's output: no two events share a key, and no two series do. Events and series are
  separate, so one key may appear in each.
- **Prefixed with your `NAME`** for events: `"fhir:Observation/abc123"`, `"ccda:<id root>^<extension>"`. An entry of a
  C-CDA inside another export (a MyChart visit record's medicines, problems, allergies, vaccines and family history, a
  CareSpace chart's allergies, vaccines and family history) keeps the C-CDA importer's key, so that file added by itself
  and the whole export hold one record.
- **No id in the source?** Use `"<NAME>:h:"` plus the first 16 hex characters of a SHA-256 over the normalised fields
  that identify the record (date, kind, title, value...):

  ```python
  import hashlib
  def hkey(*fields):
      return NAME + ":h:" + hashlib.sha256("\x1f".join(str(f).strip().lower() for f in fields).encode()).hexdigest()[:16]
  ```

- **One event for several records** (a `labitem` for a panel's results, a `lab` day for its draws): the event takes
  the key of the source record that groups them, such as the FHIR DiagnosticReport behind a `labitem`. Where nothing
  in the source groups them, use a key scoped to the day: `"<NAME>:labitem:<YYYY-MM-DD>"` (with `"|<org>"` added
  when one upload has several organisations' results on the same day) and `"<NAME>:labday:<YYYY-MM-DD>"` for the
  `lab` day event.
- **Several events from one record** (the attachments of one report or document): the first event gets the record's
  plain key, and each of the others adds `#<part>/<i>`, naming the part of the record it came from and its position
  there: `"fhir:DiagnosticReport/1"`, `"fhir:DiagnosticReport/1#presentedForm/1"`, `"fhir:DiagnosticReport/1#presentedForm/2"`.
- **Lab series:** `"loinc:<code>"` when there's a LOINC code, otherwise `"<NAME>:<code system>|<code>"`. If you split
  one test code into several series because the source reports it in different units, add `"|<unit as reported>"`
  to each: `"loinc:2345-7|mg/dL"` and `"loinc:2345-7|mmol/L"`. As a last resort, if two series still share a key
  after that (two names under one code and one unit, which C-CDA documents and spreadsheets produce), add
  `"|<name>"`: `"loinc:2345-7|mg/dL|glucose, fasting"` (the FHIR importer lower-cases and trims it). Never number
  them (`#1`, `#2`) or use any other counter: the numbers would change with what else is in the upload.
- **Result points** (`pts`) have no key. A point is identified by its series key, its time and the value as reported.
- **`problems` and `upcoming`** entries may carry a key too, by the same rules, unique within their own list.

The app ignores fields it doesn't know and keeps an event's fields as they are, so a key costs nothing anywhere else.

**How the app uses them.** `records.store` keeps the key inside the event's or series' encrypted body, and beside it
a keyed hash of it (`key_hash`, an HMAC with a secret derived from the pepper), indexed, so the import preview finds
records it has seen before without decrypting every row. Before anything is saved, an upload's records are previewed
(`server/preview.py`): an event whose key the profile already has is a duplicate and is skipped unless the person
ticks it to keep anyway, unless its source says something else of it now (#920: a key naming one record, never a
`:h:` hash nor a key scoped to a day; its body, details or Costs row differ, as a medication stopped, a problem
resolved, a claim processed do), when it's updated in place, the review saying so by kind, and an entry of the
profile-wide lists the same, both with what they were kept for Undo. Only from the same source (#955: a FHIR
resource's plain id `fhir:<type>/<id>` on the same server, from the event's or entry's `ver`, which the FHIR importer
gives as `{"server", "at": meta.lastUpdated, "of": the bundle's timestamp}` (the server: its `meta.source` up to any
`#`, which a server may stamp per write, as HAPI FHIR's `#<request id>`, else its fullUrl's base, #1022; records saved before that keyed by the stamp, `fhir:#<request>|<type>/<id>`, are keyed so once at start-up by schema version 44, #1032, and the copies a change made of them then one record each, the latest kept, by version 45, #1068; lab results row by row, #1082) and the preview gives the date of the upload,
the latest it holds, where it says none; a claim of the same insurer), never from an older version (by `at` where both
say it, else `of`; a FHIR record that names no server, as an iPhone's Health Records don't, only from one known to be
newer: both say `at`, both say `of` alike, an export's own time or a day, or the export was made after the record here
was saved), and never emptying a field the upload leaves out or sends empty; the review names each record it
would change and what changes, with a box to leave it out. A record whose plain key another source's record holds
(#967: another server's, by their `ver`) isn't that one: the preview gives it its key naming its server,
`fhir:<server>|<type>/<id>` as an upload mixing servers has it, so it's added beside the other and found by that key
when its file comes again; one here from the same server, or one saying none (saved before #955), is the same record,
as before. A connected source's pull keeps to the same rule (#971): it updates only its own source's records (by
their `ver`, else the server of the connection that pulled them), keys a record whose plain id only another source's
holds naming its server, and places no row of its own in another source's lab event; a record a connection to its
server saved saying no source is its own (#1021: a server sending a stable `meta.source` names itself so in `ver`,
not by its address). Other importers say a record's source in `ver` too where the file says it (#968: `{"source": ...}`, a
C-CDA's custodian on each entry named by its own id, a CareSpace export's clinic on its documents,
allergies and vaccines, a MyChart visit record's custodian on its medicines, problems, allergies and vaccines), so another
clinic's with the same id is added as its own (`ccda:<source>|<root>^<extension>`), and a record is updated in place
only from its own source where both say one. `ver` is stored, never served; a series adds only the
points (time and value as reported) the profile doesn't have, and a
point it has already, but whose copy in the upload says something of its range or flag that no copy there says, or
whose row in the upload's lab day is new, is added as a copy, read as one result with the copy there (#846), always
with its own row, whose labitem and lab day are kept with it even where their keys are known (#868: the same rule for
Type them in and a sync; a copy the upload gives no row of its own is left out, never a result without its lab day),
a labitem the profile has by its key holding only the rows of the results kept, as one kept anyway (ticked on the
review) holds only its own: never its report's others (#887). A result new to the profile, a text result too, is kept
with its row the same way (#878), its labitem holding that row where the labitem's key is known (a report sent again
with a result added, another source's results under a key scoped to their day). A visit's vitals have no row: a copy
of one is kept without one (#880). A lab day kept with fewer or more lab events is titled for their rows and lists
their orders (#889, `common.lab_day_counted`), as the importers make one.
A point its source sends again saying something else of its range or flag (#869: the same series key, time and value,
its row and its point's row here one record of one source, #885: each row's own key in its labitem's `keys` the same,
wherever its labitem is (#879: an Observation that came in a report, uploaded on its own, is that record), else the
labitem's key the same and one record's, a report's; never a `:h:` hash, which a copy typed or in a
spreadsheet has too, nor a key scoped to a day, `<NAME>:labitem:<YYYY-MM-DD>`, which another source's results of that
day have too) is that result, updated in place with its row, never a copy, and so is one at the time of a point here
with its value amended (#877: LDL 162, then 165, the same Observation; the old value kept for Undo): so give a labitem the key of the report it
comes in, and where it holds a day's results on their own, each row's own record's key in `keys`, as the FHIR
importer does. Another source's copy of it is a copy or a duplicate, never an update: a labitem says its source in
its `ver` (#970: the FHIR importer's its server, a C-CDA's its custodian), and one of another source, by its `ver` (or,
here, the server of the connection that saved it), holds no record of this one's, whatever their ids; one saying
none (saved before #970) is the same, as before. A sync never replaces an event
with a key scoped to a day that an upload or another source saved; it finds each row of its own day's labitem by the
row's own record in `keys`, wherever it is (#899: in an upload of the portal's own export, or a connection made before
to the same portal), and updates that row there, puts a row new to the profile in a labitem of its own beside its
result, leaves out a duplicate's row with it (#897), and joins the day's lab day rather than adding a second: its
own, else its source's (#912: one listing the portal's records, an upload's of its export, never another source's of
that date while there's one), else the earliest; its first pull's lab day joins it the same way (#910), and each lab
event is listed by one lab day. A
report's labitem the profile has is placed the same way, row by row (#881): a result its source adds to the report has
its row in a labitem of the pull's own of that report, so every row sits beside its result, in its result's import. A
labitem saved before #885 has no `keys`; a connection's take theirs from what it has read, once (schema version 40),
and at a pull the labitems of the days it reads take theirs from what the connection had read (#909): a connection's
to the same portal, and an upload's where every row is one the portal sent, collected at the same time; another
source's keep none. A text result here is that
point, and a point here that text result, where it reads as it (#874: its value read by `common.value_number`,
whichever decimal mark its file writes, with its comparator), so a file read again after a reading of it changed
between text and a number (#870: a FHIR bound, a C-CDA's "4,5", the FHIR export's "=<5" and "1,250") adds nothing. A
record without a key falls back to the same importer, date, kind and content, which is slower and easier to fool, so
give keys. A lab day stays while any of its results is new and goes when all of them are duplicates; `check()` runs
again on what's left before it's saved.
A series whose name `lab-aliases.json` doesn't know is offered an existing series at the preview (`server/labmap.py`:
by LOINC code, then by the same name written another way, specimen included, with a compatible unit; a similar name
is only offered, never filled in, #546, #569), and the person's choice is remembered for later
imports. Only the series' `name` changes; its key stays, so name a series however the source does and key it by LOINC
code (`"loinc:<code>"`, or a `loinc` field) when the source gives one.
Take a lab's name and code from `lab-aliases.json` only through `common.series_name`, `common.canonical_lab`,
`common.loinc_of` and `common.resolve_name`, never `lab_alias()` or `lab_defs()` directly: a name a profile remembered
a choice for that the list has since made a spelling of a listed lab, or given a code, is read as reported there
(`common.as_reported`, `labmap.as_reported`, #1337), so the choice is still found and the series keeps its key. A file
imported before the list gave one of its tests a code, uploaded again, is still found as here: a series keyed
`"loinc:<code>"` that the profile has no series of is compared with the same importer's series of that test in that
unit (`preview.find`).
Keys only recognise a record coming back from the same source. The same lab result from two sources (a file, then a
connected source's sync) is spotted by `server/crossmatch.py` instead: the same LOINC code (or canonical series), the
same collection time to the minute (any time that day when one side has only a date) and the same value once units
are made comparable by exact conversions only (each value read by `common.value_number`, so "4,5" is 4.5 and "=<5" is
"<=" 5, #874). It is flagged at the preview and in the result's details, never merged
by itself; the person's "same result" shows it once, with both sources. For it to work, give each point the time as
the source wrote it (a bare date as noon, `common.iso`), the value as reported in `pts[5]`, and the series' unit.
`check()` refuses a key that isn't a non-empty string, or that is used twice within one import: among the events,
among the lab series, among `problems` and among `upcoming` (each list separately). An Export everything zip holds the
records of several imports: the `sanguity` importer (`IMPORTS = True`) says which each event and lab series came from,
and two imports' may share a key (#2041), up to 5,000 of them (`KEY_SHARED`); their lab days of one date become one, but
those the person moved, renamed, merged or hid (`server/one_import.py`). It doesn't check the prefix: the
`sanguity` importer passes keys through unchanged, so a re-imported export keeps the keys the original importer gave,
and the Apple Health importer reads an export's Health Records (`clinical-records/`) with the FHIR importer, keeping
its `fhir:` keys, so the same records uploaded on their own are found as duplicates (#165).

An export's `settings.json` and `watch/` aren't records. On a server the `sanguity` importer names them in a warning, and
`python -m server.manage import` brings them back. In the phone app, which has no command line, it also returns the first as
`data["settings"]` and the second as `data["watch"]` (`server/phone_move.py`), each within limits asked before it's parsed; the app
checks both again and decides what of them goes into the profile. `settings.json` may hold `"_display": {"units": {...}}`, the units
the person who made the export sees: only the phone app reads it. No other importer returns `settings`.

### `costs`: one row per claim

`{"id", "d" (date), "ins", "billed", "paid", "owe", "status", "kind" ("medical"/"pharmacy"), "cat", "prov", "title"}`,
where `id` is the claim's event, and optionally `"ded"`: the part of `owe` that went to the deductible, where the
source says (Costs' plan years count it toward the deductible, #1127).


The claims importers (`claims_uhc.py`, `claims_bcbs.py`, `claims_csv.py`) share `_claims.py`: build.py's amounts,
care categories and drug names. One claim that several files of an upload give, or several rows of one, counts once,
as the insurer's latest word has it: voided (kept, as $0) over processed over pending, never by the files' names or
order, but a row one file has both voided and live was sent again, and counts (`Claims.settled`). A claim's detail also carries `visit`, a hint for linking it to a visit or stay
from another import: `{"date", "end" (when it spans days), "provider", "facility": true (a facility bill)}`. Within
one import, a facility bill inside one of that import's stays is filed under "Hospital stay (facility)", as build.py
does; a claims-only upload has no stays, so linking across imports (and re-filing those bills) is left to a later
step that reads the hint. build.py is one such step: it re-files them against the stays from all its sources.

**Claims as FHIR (#92).** The FHIR importer reads CARIN Blue Button `ExplanationOfBenefit` resources, what insurers'
patient-access APIs and Medicare Blue Button 2.0 give (in a Bundle, a bulk export's NDJSON, or a sync's pull), into
the same records (`server/importers/_fhir_claims.py`, which uses `_claims.py`'s care categories and drug names):
a `claim` event per medical EOB and an `rx` event per pharmacy one, keyed `fhir:ExplanationOfBenefit/<id>`, with the
claim detail above (plus `plan`, `network`, and for fills `drug`, `ndc`, `daysSupply`) and a Costs row. Amounts
come from the EOB's `total`, else its items' `adjudication`, by category code: billed = `submitted`, plan paid =
`benefit` (else `paidtoprovider` + `paidtopatient`, else `payment.amount`), your share = `memberliability` (else
`copay` + `deductible` + `coinsurance`). Institutional lines carry their revenue code padded to five digits, as
UHC's do, so facility bills are recognised the same way, and one inside a stay from the same import (an Encounter)
is "Hospital stay (facility)". Status is `Denied` (the whole claim; denied lines are listed on the line), `Pending`,
`Paid` or `Processed`. A claim that an adjusted claim replaces (`related` "prior", or "replacedby") is kept hidden,
with status `Replaced` and amounts of 0 (its own under `original`), so nothing counts twice, and a sync that brings
the adjustment later marks the one it saved before. Coverage only names the insurer and plan; cancelled and
entered-in-error EOBs are left out with a warning.

**Home readings and Sanguity's own FHIR export (#205).** An `Observation` the Patient measured (its performer the
Patient) of blood pressure, body temperature, blood oxygen or glucose is a home reading: the FHIR importer puts it in
`watch` (`bp_readings`, `temp_readings`, `spo2_readings`, `glucose_readings`), with the device that took it
(`Observation.device`) as its source, and one with no device as typed in. It also reads what Sanguity's FHIR export
writes in codes of its own ([docs/fhir-export.md](fhir-export.md)): the phone's daily measures into `watch` metrics,
ECGs (the waveform's `SampledData` as `ecg_waves`) and irregular rhythm notifications into `ecg`, `Communication`s into
`message` events (one per conversation, by `inResponseTo`), a `DocumentReference`'s record kind, a `MedicationStatement`'s
prescriber from the `MedicationRequest` it's based on, a visit's note from its `Encounter`'s narrative, and a decimal's
precision as written ("2.0" stays "2.0"). Cycle records in such an export are left out, with a warning.
A `DocumentReference`'s file keeps the first LOINC coding (`http://loinc.org`) of its `type` as `docType` (#1401):
`11502-2` makes it a Lab report on the Documents page, `57133-1` a Referral, `57833-6` a Prescription and `59284-0` a
Form or consent, unless it's a key document, a bill's file or a lab PDF's; any other type is kept but gives no Kind.
A document imported before keeps the Kind its record's kind gives until its source is imported again.

### Payments files (`outOfPocket`, #1163, #1164)

Sanguity doesn't connect to banks, cards or HSA accounts: payments come from files a person downloads and uploads.
Four readers share [`server/importers/_payments.py`](../server/importers/_payments.py):

- `payments_csv.py` (`CHOOSES = "csv"`, `ALL_FIRST = True`, `REMEMBERS = ("categories", "words")`): any spreadsheet
  (CSV), Actual Budget's two transactions exports among them. Read whole first so a hand-made file of care is ready as
  it is; the review offers to choose instead.
- `payments_firefly.py` (`CHOOSES = "firefly"`): Firefly III transactions CSV exports.
- `payments_ofx.py` (`CHOOSES = "ofx"`, `ACCOUNT_LOOKUPS = True`) over `_ofx.py`: OFX and QFX downloads (SGML by its
  own tokenizer and XML through a target that builds no tree, both refusing declarations). Note: a stray `.ofx` in a
  mixed upload makes the whole upload read as OFX, with the other files listed under "Not read".
- `payments_qif.py` (`CHOOSES = "qif"`, `REMEMBERS = ("categories", "words")`): Quicken Interchange Format files.

`_payments.py` holds the choice and its check (`check`, refusing anything not offered with `REFUSED`, never echoing),
`clean`, `masked` / `masked_account` (#1956: runs of 9+ digits in payees/memos and 5+ in accounts keep only their last
four), `Keys`, `group_of`, and `KINDS` (the labels, lists, flags and words legend shown on **Profile → Dashboard →
Costs** via `settings.CHOICES["costs.paymentChoices"]`).

A `CHOOSES` importer is read twice: first for names and counts (`choices`, with no payments unless `ALL_FIRST`), then
with a choice (`choice`), and only chosen rows ever leave `parse`. Each importer remembers only what its `REMEMBERS`
allows (all keys when omitted); OFX stores accounts by per-profile HMAC lookups beside their display labels
(`"<lookup> <label>"`). Once saved or discarded, the uploaded file is deleted (`jobs._drop_read`); while waiting in
review it is kept encrypted, left out of **Export everything** (`jobs.held_back`), and discarded after 7 days
(`jobs.sweep_waiting`). File names in import history go through `_payments.masked_filename`.

Source labels match in `oop.FILE_SOURCES`, `SRC_LABELS`, `www/js/costs.js` (`OOP_SRC`), and `taxreport.SRC` (none
saying "bank", "account" or "export", #1163).

To add a new payments format:

1. Set `CHOOSES` on the importer and add its entry to `_payments.KINDS` (and `_payments.FORMATS`).
2. Add its source label to `oop.FILE_SOURCES`, `SRC_LABELS`, `costs.js` `OOP_SRC`, and `taxreport.SRC`.
3. Add its `NAME` to `diagnostic.IMPORT_FORMATS` and its `CHOOSES` key to `diagnostic.PAYMENT_KINDS`.
4. Add fictional fixtures under `tests/fixtures/importers/<NAME>/`.

### Lab spreadsheets: matched columns, refusal and template (#1383)

`csv_labs.py` (`NAME = "csv"`) reads lab result spreadsheets (`.csv`, `.tsv`, `.txt`) when the header names the date,
test and value columns (`REQUIRED = ("date", "test", "value")`). One whose column names it doesn't know waits in the
import's review for its columns to be matched by hand, or is read with those remembered for exactly that header row
(`csv_maps`, `server/csvmap.py`; see [docs/database.md](database.md)), forgotten with the import's Undo unless another
import was read with them since. Only where the columns can't be matched does `csv_labs.refusal(files)` say why
("`refusal(files)`" above).

A header's notes, in parentheses or brackets, are otherwise passed over ("Low (mmol/L)" is the low limit), but one that
says `critical`, `crit`, `panic` or `alert` names no low, high or range column: those limits aren't the reference range,
and the column is said as not read. Matched by hand, it's read as chosen. Where a low or high column leaves a row's low
above its high, those limits aren't used: the row's range column is, where it reads, and the review says so; else the
result has no range, and the review says the range couldn't be read. (Type them in keeps what's typed.)

`GET /api/import/templates/lab-results.csv` (`server/routes_uploads.py`, signed-in accounts only; hidden in public
demo mode) serves `csv_labs.TEMPLATE` as a download, `lab-results.csv`. The upload failure card links to it alongside
**Sources → Type records in**.

### PDF lab reports: layouts

`pdf_labs.py` (`NAME = "pdf-labs"`) reads the lab reports that Quest's and Labcorp's patient portals give as PDFs.
It recognises an upload of PDFs only (a PDF that came with another export is that export's document). Where no
importer recognises an upload and one of its PDFs is a report it knows, it reads the PDFs and leaves the other files; a
server looks for that report in the first 20 PDFs by name, for 30 seconds at most, and not where a CSV or TSV file is
among the files. It extracts each page's text with
[pypdf](https://pypi.org/project/pypdf/), in a separate Python process with a size cap
(`MAX_BYTES`), a page cap (`MAX_PAGES`), a time limit (`TIMEOUT`) and, where the system has one, a memory limit.
There's no OCR: a scan with no text layer is refused with a message saying so.

Each lab's layout is a small module in [`server/importers/pdf_layouts/`](../server/importers/pdf_layouts/) (`quest.py`,
`labcorp.py`): `recognise(lines)` says whether page 1 is that lab's report, regexes find the table's column
headings (`HEADER`), the collection date, when it was reported, ordering provider and specimen number above it (read
again for each report a PDF holds), panel headings, and lines to
skip; and `row(cells)` reads one table line, split into cells at gaps of two or more spaces, into its name, value,
flag, unit and range, or returns None. **Never guess:** a line in the table that `row` doesn't read is a warning
naming its page and line, and a PDF no layout recognises (or two do) is refused. The package's docstring has the
contract, and its helpers (`is_value`, `is_number`, `is_unit`, `is_range`, `range_and_unit`) read the parts most
layouts share; a row's range is read by `common.range_text(range, decimal_comma, whole=True)`, the one parser of a
range as text (#850), and its value by `common.value_number(value, decimal_comma)` (#870, a bound's too: "=<5",
Quest's "> OR = 60"), each with the decimal mark the layout says its lab writes, `DECIMAL_COMMA`. Quest and Labcorp are
US labs (`False`): "1,250" is 1250, and "0,500" isn't read. A layout that leaves it out reads as a source that
doesn't say: "0,500" is 0.5, and "1,250" isn't read. A value or a range that isn't read is kept as printed, a text
value or a range not used for the flag, which the upload's warnings say.

To add a layout:

1. Copy `quest.py` or `labcorp.py` to `pdf_layouts/<lab>.py` and change the names, regexes and `row`.
2. Add a function for a fictional report in that layout to `tests/fixtures/importers/pdf-labs/generate.py`, write it
   to `<lab>/<lab>-report.pdf` from `main()`, and run `python3 -I tests/fixtures/importers/pdf-labs/generate.py`.
3. Write `<lab>.expected.json` from the importer's output once you've checked every row against the PDF (the fixture
   test and `tests/test_importer_pdf_labs.py` check that every layout has one).

### The optional keys

| Key | Shape |
|---|---|
| `upcoming` | `[{"t": "2026-12-01", "title", "who", "where", "dx", "procs"}]`: future appointments |
| `problems` | `[{"name", "type", "date", "status", "src"}]`: the problem list. An allergy or intolerance (#179) has type `"Allergy"`, name `"Allergy: <substance> (<reactions>)"` and, as recorded, `substance`, `reactions` (a list), `severity`, `criticality`, `code` and `system`: `common.allergy()` builds it, as the C-CDA and FHIR importers do. One whose words or code say none is known keeps the words its entry says beside them (a note, a comment, a reaction, a second code, or its own code where that has no words) as `note`, so it's listed (`common.with_note()`) |
| `familyHistory` | `[{"relation", "code", "name", "conditions": [{"name", "code", "system", "onset", "death", "note"}], "deceased", "deathAge", "note", "date", "src", "key"}]`: family history (#1134), one entry per relative as a record says it (`common.family_member()`); keyed like `problems`
| `milestones` | `[{"date", "label", "primary": true}]`: named dates for chart markers. Since #39 they are a profile setting, changed on the profile's page; an import's are kept but not shown (an older export loaded back in whole brings them into its settings) |
| `clinicWeights` | `[[time, pounds, where]]`: weights measured at visits, charted with the scale's |
| `outOfPocket` | `{"payments": [{"d", "payee", "group", "amount", "account", "memo", "est", "key"?, "hsa"?, "receipt"?, "claim"?}], "exported", "range", "excluded", "balance"}`. Optional per payment (#55): `key` a source key, `hsa` `"HSA"` or `"FSA"`, `receipt` the key of a document event holding its receipt, `claim` the key of the claim event it paid. The served records add `oop` (server/oop.py): where each payment came from, its HSA/FSA tag, the claim it was matched to and what is counted; an import's own `oop` is ignored. A payments spreadsheet (`payments_csv.py`, #1163) brings only these, keyed `payments-csv:h:...` (`payments-firefly:h:...` from a Firefly III export, #1164) (`payments-ofx:h:...` from an OFX or QFX file) (`payments-qif:h:...` from a QIF file), which is how Costs says "From a payments file you uploaded" ("From a Firefly III file you uploaded") ("From an OFX or QFX file you uploaded") ("From a QIF file you uploaded") |
| `watch` | `{"metrics": [{"key", "name", "unit", "group", "pts": [[day, value]]}], "exercise": [{"key", "start", "end", "name", "kind", "minutes"}]}`: daily wearable data in the shape `watch/receiver.py` writes. It isn't kept with the records: an import saves it with `watch_store.save_import`, as that import's own (so undo can take it away), merged day by day with what the profile already has (see the Apple Health importer). Some differ: `glucose_meter`'s points are `[local time, value]`, a meter's readings each on its own (`server/glucose.py`, #181); `glucose_dist`'s and `glucose_hourly`'s values are lists, a CGM day's readings counted by whole mg/dL (#234) and by hour of the day with their percentiles (#303), made by `glucose.summary` as the receiver's are. It may also hold `"ecg"`, a watch's ECG recordings and irregular rhythm notifications, and `"ecg_waves"`, `{key: waveform}` with their samples, which `save_import` keeps as files of their own (`server/ecg.py`, #182). Readings one by one are lists of rows, `bp_readings` `[time, systolic, diastolic, pulse, source, app]`, `temp_readings` `[time, °C, source, app]`, `spo2_readings` `[time, %, source, app]` and `glucose_readings` `[time, mg/dL, source, app, meal]` (the phone's from `watch/receiver.py`; typed in at home with the app `"Typed in"`, `server/manual_items.py`, #224), merged across imports by minute, source and app. A metric's `typed`, `[day]`, lists the days whose value was typed in on Sources (an import of origin `manual`, #783): `watch_store.rebuild` marks them and a merge keeps the mark with the day's value, so a weight typed in is never left out as a scale's (`measures.scale_left_out`, the page's `weightsOut`) and is said as typed in. A day typed in is the one shown, over the receiver's or another import's of that day whichever came first, until another typed in replaces it or its save is undone (#822). The receiver's summary may also hold `med_doses`, `[time with its offset, medication, "taken" | "skipped", dosage, units, app]`: Apple Health's Medications doses from Health Auto Export (`server/med_log.py`, #235) |

## Shared helpers: `server/importers/common.py`

The pieces build.py uses, as plain functions (standard library only):

| Helper | |
|---|---|
| `iso(s)`, `ymd(s)`, `num(s)`, `strip_html(h)` | Dates to ISO, `YYYY-MM-DD` from the start of a string, the number in `"<0.5"`, HTML to text |
| `real(s)`, `@says_impossible_dates` | An ISO date or time when it's on the calendar and the clock, else `None` (#1360: `2026-02-30` is never moved to Mar 2); `iso`, `ymd`, fhir's `iso` and ccda's `cda_time` read through it. A `parse` decorated with it adds one warning naming the dates it refused (or, with nothing left to show, says them in its refusal) |
| `canonical_lab(name=None, loinc=None)` | The series name from [`lab-aliases.json`](../lab-aliases.json), by LOINC code or by name/alias; never by a name the list gives another code than the lab's (#1954) |
| `series_name(name, loinc=None, *panels, specimen=None)` | The name an importer gives a lab's series: `canonical_lab`'s, else the source's own; for a name the list gives a lab of another code, that lab's (its display, else its name) with `" (LOINC <code>)"` after it (#1954); with no code, one of the list's names in a specimen that isn't blood, or in a panel of nothing else, is told apart, "Glucose (urine)"; in a panel that may hold blood tests too ("CMP + UA") it stays the list's |
| `loinc_of(canon)`, `lab_defs()`, `lab_alias()` | The LOINC code for a series; the alias table itself |
| `lab_display(name)`, `lab_names(names, rows, reserved)`, `display_name(name, nicknames, shown)` | Sanguity's name for a lab (#1332): `lab-aliases.json`'s `display` for a series named exactly as the lab is there, or `"<that name> (<org or unit>)"` with the same brackets (never through an alias); `{name: Sanguity's name}` for a profile's series and its result rows' own names, one that would read as another series' name left out, a visit's Vitals' and a watch's chart names (`reserved`, `records.watch_charts`) among them (the records' `labNames`, which `python -m server.manage lab-names` prints for the names not in the list, #1336); and the name a series is shown by, the user's (`labNicknames`) before Sanguity's before the name itself. Only what people read: never a key, a match or an export's code. `renamed(name, nicknames, shown)`: whether that name is the user's own rename, one that reads neither as the name itself nor as Sanguity's name for it in the records' `labNames` (`shown`; letter case and punctuation aside, so a default name such as "Platelets" is none), as the page's `labRenamed` has it: only then does a share link's page say the report's name (#1335) |
| `tidy_lab_name(name)`, `panel_name(p)` | A lab name the list doesn't know as it's shown (#1334): spacing collapsed, a trailing `:` or ` -` dropped, `, Auto` dropped after `%` or `Absolute`, one trailing qualifier bracketed (`%`, ` percent`, ` Absolute`, ` Relative` after a white-cell word, `, UA` as `(urine)`, `, CSF`), capitals recased by `panel_name`, a port of the page's `panelName`; trailing brackets (an org's own brackets too) never changed, and a name outside ASCII or with a bracket elsewhere or unpaired left as it is. `lab_names` sends it under the same guard, and drops one that reads as any name, spelling or display in `lab-aliases.json`. Server only; [`tests/fixtures/lab-name-tidy.json`](../tests/fixtures/lab-name-tidy.json) holds the vectors both languages are checked against |
| `lab_panel(name)` | The panel `lab-aliases.json`'s `panels` puts a lab in (by its name or the canonical name it spells), `""` for none: the records the page reads put a series whose report gave no panel there (#994) |
| `unit_norm(u)`, `unit_for(canon, u)`, `unit_key(u)` | Units in a comparable form ("x10E3/uL" = "10*3/uL" = "K/uL"; mEq/L = mmol/L for sodium and friends) |
| `resolve_name(name, unit, org, labs)` | The series to add a result to: the canonical one when units agree, `"<name> (<org>)"` when they don't |
| `stay(admit, discharge, where, org, how, exact=None)` | A hospital stay event from real admit/discharge dates |
| `inferred_stays(admissions, inpatient_ts, org)` | Hospital stays guessed from inpatient results, for sources without admit/discharge dates |
| `immunization(vaccine, src, **fields)`, `dose_text(n, of)` | An immunization's title, sub line and detail (#179); a dose number as `"2"` or `"2 of 3"` |
| `allergy(substance, reactions, severity, criticality, status, date, src, code, system)` | An allergy's entry of `problems` (#179) |
| `family_member(relation, conditions, name, deceased, death_age, note, date, src, code)` | An entry of `familyHistory` (#1134): one relative as one record says it; `relation_word(code, said)` the v3 RoleCode in plain words, `age_text(value, unit)` an age as text |
| `refuse_xml_decls(raw, said)` | ValueError(said) when an XML document declares a DOCTYPE or an entity, read by expat in the document's own encoding up to its root (#1535): C-CDA's and OFX 2's readers |

The stay helpers return `{"t", "title", "sub", "detail", "end"}`; add an `id` and `"k": "stay"`. If a helper is
missing something your format needs, add to it rather than copying it, and keep build.py's output unchanged
(`tests/test_importers.py` checks).

build.py reads each export in sources.json with its importer (`epic_mychart`, `carespace`, `claims_uhc`,
`claims_bcbs`), imported by name so that it never loads an importer needing more than the standard library, and
joins the results into one data.json: new ids in source order, document links under each source's served prefix,
no source keys (edits to a setup build find events by their content), lab series of the same name shared when the
units agree (else `"<name> (<org>)"`), facility bills re-filed into another source's stays, and transfers between
hospitals. Those modules, and `common.py`, must stay standard-library only.

## Rules

- **Standard library first.** Importers run inside the app, so the packages in requirements.txt are there (pypdf, for
  `pdf_labs.py`, is one), but a new dependency means changing requirements.in and its lock files, and it must install
  on 32-bit ARM. Keep it out of `common.py` and the registry, which build.py imports with the standard library only. Parse XML with `xml.etree.ElementTree` (its
  expat parser doesn't fetch external entities), after `common.refuse_xml_decls`, and never with anything that does.
- **Treat every upload as hostile.** Don't open paths that aren't in `files`, don't follow paths from inside a
  file to elsewhere on disk, don't run anything from it, and stream large files rather than reading them whole.
- **A date that isn't on the calendar is refused, never moved.** Read dates through `common.real` (or a reader that
  does, above) and decorate `parse` with `@says_impossible_dates`, so `2026-02-30` leaves out what only it dated
  with a warning, as `csv_labs` and `pdf_labs` already refuse one.
- **Deterministic output.** The same upload gives the same records: no `datetime.now()` in the records, sort what
  you collect from dicts or folders.
- **Never put real records in the repo.** Fixtures are made up: fictional people, providers and values, like
  `demo/`. Change every name, date and number in anything derived from a real export: `tools/anonymise.py` does
  most of it ([docs/anonymising-exports.md](anonymising-exports.md)), and you check the rest by hand.

## Fixtures and tests

Put each sample upload in its own folder under `tests/fixtures/importers/<NAME>/`:

```
tests/fixtures/importers/myportal/
  minimal/                  one upload, unpacked: the files as the person would upload them
  minimal.expected.json     optional: the exact {"data": ..., "warnings": [...]} parse() should return
  with-documents/
```

`tests/test_importers.py` finds them by itself. For every fixture folder it checks that the registry picks
`<NAME>` (so your `detect` beats everyone else's on your files), that `parse` keeps to the contract, and, where
there's an `.expected.json`, that the output matches it exactly. Write an `.expected.json` by running your
importer once and reading the result carefully. Add your own `tests/test_importer_<name>.py` (unittest, like
the others) for edge cases (bad input raising `ValueError`, warnings). CI runs every `tests/test_importer*.py`,
so it needs no change for a new importer.

The fixture folders are also the sample imports pack for testers (`tools/make_samples.py`, one zip per folder): add
a new folder to the tool's `CASES` and a row to the table in `tools/sample-imports-README.md` (what it is, what
lands, the review's notes), or the tool refuses to build and `tests/test_make_samples.py` fails.

Fixture files of every type are committed (the `.gitignore` rules that keep out health data, such as `*.xml` and
`*.pdf`, make an exception for `tests/fixtures/`), so a fixture must be fictional.

```sh
python -m unittest discover -s tests -p "test_importer*.py" -v      # what CI runs: the registry and every importer
python -c "from server import importers as i; print(i.run(i.files_in('tests/fixtures/importers/myportal/minimal'))['warnings'])"
```

## The registry: `server/importers/__init__.py`

| Function | |
|---|---|
| `read(found, name, files, cycle, money_out, reported, choose, hints, scan, account_key, ..., dates, prefer)` | What a job reads, in a child. An importer that `CHOOSES` is given the format's remembered or reread choice (`choose`) and the profile's care words (`hints`), and its `choices` and `choice` come back beside the data. With no match, an importer's `refusal` is raised as its `ValueError`, after `found(NAME)` (#1383). An importer with `ACCOUNT_LOOKUPS` is also given the profile's account key. |
| `importers()` | Every importer module, by `NAME`. A module that fails to import or lacks `NAME`, `LABEL`, `detect` or `parse` is logged and left out, as is one whose `NAME` doesn't match the pattern or is shared with another module. Modules starting with `_`, and `common`, aren't importers. |
| `get(name)` | One importer by `NAME`. |
| `files_in(folder)` | The `files` dict for an unpacked upload. |
| `scores(files)` | `[(score, module)]`, best first. |
| `match(files)` | `{"importer": module or None, "score", "tied": [modules with the same score]}`. |
| `run(files, name=None)` | Parse with the named importer or the best match and check the result: `{"importer", "label", "data", "warnings"}`, or `ValueError`. |
| `check(out, files=None, imports=False)` | Problems with a `parse()` result, as sentences; `[]` when it keeps to the contract. `imports`: an `IMPORTS` importer's, whose keys are unique within each `imp`. |

## Importing from the browser: `server/jobs.py`

An upload is imported as a background job, so the page stays usable while a large export is read. One worker thread
runs the jobs in turn. A job opens the upload's files (decrypted temporary copies), picks the importer with `match()`
unless the person asked for one, calls `parse()`, and `check()`s the result, all in a child process (`server/sandbox.py`,
`importers.read`, #1186): a new interpreter with at most 1.5 GB of memory and 10 minutes, so a file crafted to take
either takes the child's, the server goes on answering, and the file is refused ("This file needs more time or memory
to read than this server allows."). What `parse()` returns comes back pickled and is read as plain values only
(dicts, lists, strings, numbers, None; and `fhir.Decimal`, listed in `sandbox.VALUES`), so return nothing else.
At most `sandbox.MAX_RESULT` (64 MB pickled) comes back at once; the watch summary's `ecg_waves` come back a
recording at a time instead (`importers.in_child`), at most `importers.MAX_WAVE_SAMPLES` samples and
`importers.MAX_WAVE_BYTES` packed in all, and stay packed (`ecg.as_text`) until `watch_store` writes their files. It then saves everything in one
transaction: the records (`origin` "upload", `format` your `NAME`) and their document links. An import from an upload
adds to the profile's records and never replaces them.

In the phone app the files come as spans of one open file (`handed.Handed`) to a reader of the app's own (`server/reader.py`),
and what `parse()` returns comes back as JSON, so it must be plain values that JSON has. The app then checks it all again,
your `NAME` and the kinds of records you bring among it: list those in `importers.BRINGS`.

- A `{"type": "file", "url": "<path in the upload>"}` link is indexed to the stored, sealed copy of that file in the
  upload's folder, so the document still opens after the temporary copies are deleted.
- An importer with `READS_SCAN = True` (`scan_labs`, a stored document read again for its lab results, #1672) is
  never picked by `detect()`; `jobs.read_results()` copies the document into an upload of its own and names it. Its job
  first runs text recognition (`ocr.layout`) in the worker, shown as the stage "reading", and `importers.read` passes
  `parse(files, scan=…)` the pages as strings and small numbers only (no pictures): each page's `source`, `lines`,
  `none` and, for a recognised page, `marks` (each line's words as `[start, end, confidence]`). `parse` reads them
  through `scan_read` and returns `scan`, `{"rows", "unread"}`: each result as read with its marks in plain words
  (`checks`), and each table line not read as a result with the reason. `importers.read` passes `scan` on only in the
  shape `_scan_ok` checks (at most 5,000 of each, every field typed and capped); otherwise the job fails with "The
  scan's rows weren't in the expected shape." Lines not read are no refusal: only a report with no row and no such
  line is. Without a `scan`, `parse` reads a PDF's own text (its rows unmarked, no line listed) and refuses a picture.
  The child is untrusted, so `jobs._read` checks its answer again in the server: `_scan_ok`, then `_scan_covers`
  (every result the data would save is one of the scan's rows, each row at a line of its own; else "It held a result
  that isn't among the values listed to check."). The preview and the job's summary, both sealed, hold `scan` with a
  `state` for each row and line: "to check" for a recognised row, a row with a check and every line not read, else
  "as read". `jobs.confirm` refuses (409) while any is "to check", and a read that lists only lines not read waits in
  its review instead of being cancelled as holding nothing.
- **The confirm step for a scanned read.** The review of a `scan-labs` job draws a card, "Check each value against the
  page" (`www/js/scan-check.js`): every value read beside its crop of the page (drawn in the browser, from the page's
  picture that the server keeps sealed while the review waits; never stored), the marks it carries in plain words after
  "Check this:", and what was decided of it. For each value the person can Confirm as read, Change… (a form prefilled
  with the value as read) or Leave out; a table's unmarked values can be confirmed together, and a value with a mark
  only on its own. Each line not read is typed in (Type it in…) or left out (a table's lines can be left out together, after a question), and the report's date, ordering provider
  and specimen are confirmed or changed. Each decision is `POST /api/profiles/{pid}/jobs/{id}/scan`
  (`{"confirm", "change", "leave", "add", "undo"}`, at most 10,000 refs (64 KB a request at nginx); an editor of the profile only), rebuilt by the
  pure `scan_labs.rebuild`; the page pictures are `GET …/jobs/{id}/scan/page/{n}`, served only while the job is in
  preview (`Cache-Control: no-store`). A character read changes only through a `change` or `add` the person typed, which
  is checked as a result is (value, range, unit, flag, name). The review's Add stays disabled while anything is "to
  check". A changed or typed-in result is saved with `fixed` in its lab detail, and its drawer says who typed it.
  A page with no picture (a TIFF or fax page, or a JPEG whose EXIF orientation isn't 1) says to compare with the
  report itself.

  States: "To check", "Confirmed", "Changed from {was} to {now} by {name}", "Left out", "Typed in by {name}", and "Read
  from the page's own text, as printed" (a page that had a text layer: nothing to check).

  Marks on a value (`scan_read.CODES`), shown after "Check this:":

  | Code | Words |
  |---|---|
  | `unsure` | Text recognition was unsure of "{word}" on this line. (the least confident word is under 80, of 100) |
  | `tenfold` | Read as "{v}", about ten times / a hundred times the printed range ({range}). A lost decimal point reads this way. Or: about a tenth / a hundredth of the printed range ({range}). A missed digit or a misplaced decimal point reads this way. |
  | `decimals` | Read as "{v}" with {no / N} decimal places, where the printed range ({range}) has {M}. |
  | `flag` | Read with the flag "{f}", which doesn't fit "{v}" against the printed range ({range}). Or: Read with no flag, though "{v}" is outside the printed range ({range}). |
  | `norange` | Its range wasn't read, so the value couldn't be checked against it: compare it with the report. |
  | `glued` | The value and its flag were read run together ("{cell}"). |
  | `stray` | Stray marks were read on this line ({marks}). Specks on a page can hide a decimal point. |

  Lines not read as results, with the reason shown (`scan_read.WHY`): `not_result` (in the results table, but couldn't be
  read as a result), `not_number` (its value was read as "{v}", which isn't a number as printed), `no_table` (the
  table's headings weren't read on that page), `panel_digits` (looks like a section heading but holds numbers),
  `panel_empty` (nothing was read under a heading), `undated` (when the results were collected wasn't read) and
  `outside_table` (outside the results table). No sentence says what a value means: each says what was read and why
  to look.
- A `ValueError` from `parse()` is shown to the person as it is, so word it for them. Anything else they see as "the
  importer stopped with an error", and its traceback goes to the app's log.
- A failure at any point rolls the transaction back. A failed import leaves no records and no documents behind, and
  its upload is removed unless another import uses it (#547).
- When no importer matches, the message lists every `LABEL` and asks for an issue with an anonymised sample.

| Route | |
|---|---|
| `POST /api/profiles/{pid}/uploads/{upload_id}/import` | Owners and editors. Optional `{"importer": NAME}`. Returns `{"id"}` (202). |
| `GET /api/profiles/{pid}/jobs/{id}` | `state` (queued, running, done, failed), `stage` (detecting, parsing, saving), `importer`, `label`, `counts`, `range`, `warnings`, `message`. |
| `GET /api/profiles/{pid}/jobs` | The profile's 20 most recent jobs, newest first. With `?state=preview` (or another state), every job in that state instead: Sources' "Waiting for you" lists them through `GET …/look` (look.py), with what else needs a look. |

## Import history and undo: `server/history.py`

Every import can be undone as a unit, so an importer never needs a clean-up of its own. Undo removes, in one
transaction, the import's records and documents (they cascade from its `imports` row), the upload's raw files unless
another import still uses them, and its watch data. Each import's `watch` is kept as its own sealed file
(`<profile>/watch/imports/<import id>.json`) and the merged file is rebuilt from those, so undoing one takes away
exactly the days and workouts it brought. The corrections an uploaded Sanguity export brought, its changes to medications
(hidden, stopped, edited) and their supply settings go too, but for those changed since (`server/brought.py`), and what hangs on a medication one renamed (doses, reminders) goes back to its old
name; when two imports each gave a different medication the same name, those logged in between stay under that name or go
to one of the two, by which is undone first. The rest of what it put back stays, a bill too: one that names a document of
the import holds the undo until its file is taken off it, as any bill does. Anything an importer writes outside its `parse()` result can't be undone:
don't. Records typed in on the Sources page (`server/routes_manual.py`, origin `manual`) are one import per save, built in
the same shape as an importer's output and undone the same way, with the uploads that hold their attached files.

| Route | |
|---|---|
| `GET /api/profiles/{pid}/imports` | Anyone the profile is shared with. `{"can_undo", "imports": [...]}`, newest first: `id`, `at`, `origin`, `label`, `by`, `files` (and `not_read`, the upload's files not read, when there are any), `counts`, `range`, `state` (active, undone), `can_undo`, `note`, and `takes_back`, how many corrections an export's import brought, which its undo takes back, with `takes_back_meds`, how many changes to medications. |
| `POST /api/profiles/{pid}/imports/{id}/undo` | Owners and editors. A setup build import is refused (409): the next rebuild would bring it back. A command-line import is undone, but what it replaced can't come back. `?at=` (optional, the entry's `at`): another import with that id is refused (404), as is one undone already (#512; ids are never used again since schema version 37). |
