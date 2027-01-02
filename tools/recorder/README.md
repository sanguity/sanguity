# The reference recorder's layout and canonical form

The recorder writes down what the server makes from made-up files, layer by layer. A second writer (the Rust one)
writes the same layout, and a comparison reads both. This file is the contract: what it says, `canon.py` does. A change
to a rule is a new format number. The format described here is **1**.

## Layout

```
<out>/made.json
<out>/<case>/case.json
<out>/<case>/<layer>.json
```

- `made.json`: see below.
- `<case>/case.json`: `{"zone", "instant", "files", "choices", "random", "failed", "logged"}`. The time zone; the instant the clock
  was fixed at, as `2026-11-15T12:00:00Z`; the names of the files uploaded, in order; the choices made, one object for
  each; `random`, the random values given out, a list of strings in the order given (bytes as hex), `[]` when none; and
  `failed`, only where something did: `{"load", a layer's name or "logged": <refusal>}`; and `logged`, only where the
  server logged a warning or an error (see Running it). It is written after the case's layers, so a case without it
  didn't finish.
- `<case>/<layer>.json`: one layer's output, `null` where a layer has nothing to record in a case.

A recording holds nothing else.

Each case runs in a process of its own with a new data folder, so adding a case changes no other.

`keys/<module>.<function>.json` (written by `keys.py`, no `case.json`) is one function that makes a record's key: a list of
`[arguments, result]`, the result `~refused` where it raises. A time is given as its ISO text (the function takes the
datetime), bytes as hex, a C-CDA entry as its ids' `[root, extension, nullFlavor]`. Its `made.json` also holds `cases`,
`{"keys": [the file names without .json]}`, written before the first function runs, and `done`, `true`, written last.

Case names are folders under `<out>`: `upload/<importer>/<case>`, `refused/<file>`, `accepted/<file>`, `together`,
`demo`, `big`, `old/<version>`, `made/<name>` (made up through the server's own functions), `startup/<name>`,
`folder/<name>`. A variant in another time zone adds
`@<zone>`. The base is time zone UTC at `2026-11-15T12:00:00Z`.

`refused/<file>` is a file under `tests/fixtures` that is turned down; `csv/odd_headers.csv` waits for its columns to be
matched. `accepted/<file>` is one that is taken and is part of no upload case (`cases/accepted.py`;
the Apple Health export goes in with cycle tracking on, so that its cycle records are kept). Every other such
file is named in `cases/refused.py`, with why it is no case.
`together` is every upload case into one profile, in the order of their names; `demo` and `big` are the demo and
`demo/generate.py --big`, both ending 2026-11-15. The `@America/New_York` and `@Pacific/Auckland` cases are at
`2026-11-16T02:30:00Z`, the 15th still in the one and the 16th in the other. A case that adds a profile (`demo`) is
recorded as that profile, its `uid` fixed. A `big` recording takes about a minute and 1 GB of memory, most of it for
the hashes of its large layers; one made without its `fhir` layer was 2.5 MB (the demo: 2.3 MB, and 15 MB with
`--whole`). So
`check.yml` records `big` only once, with one layer; that it is the same twice is checked where
`tests/test_recorder_cases.py` runs with `RECORDER_BIG=1`, which is for `recorder.yml`.

### made.json

```
{"format": 1, "code": {"commit": "…"}, "python": "…", "sqlite": "…", "unicode": "…", "pypdf": "…",
 "cases": {"<case id>": ["<layer>", …]}, "private": true, "done": true}
```

- `format`: the number of the format.
- `code`: `{"commit": …}` for a checkout whose `server/`, `demo/generate.py` (`made.GENERATOR`) and the top folder's
  JSON files the server reads (`made.ROOT_JSON`) are as committed, else `{"digest": "sha256:…"}` of those files. It and
  the versions are never compared.
- `cases`: what the recording is meant to hold, each case with the layers it has a file for, `case.json` aside. There is
  at least one case, and at least one layer in each. It is written before the first case runs, so that a case or layer
  that died or was lost is noticed, even when both recordings lack it.
- `private`: there, and true, only for a recording made from someone's own files. A comparison then prints only counts.
- `done`: true, added once everything was written. A recording that ended early, or in which a
  case's process died, lacks it, and can't be compared.

`made.py` writes the file (`made.write(out, code, cases, done=…, private=…)`); any writer of a recording uses it.

### Comparing

`compare.py A B` says where two recordings differ. They are the same when both hold what both `made.json` name, and
every value is equal and in the same order, once one side's random values are renamed one for one into the other's,
across a whole case. A case whose `case.json` has `failed`, on either side, can't be called the same: the differences are
printed all the same, its own other layers among them, then the case and what failed (of a private recording, only how
many cases), and it exits 2. What the server logged (`logged`) differs like any
value where both `made.json` name the same `code`; where they name different code, as a second writer's does, the cases
whose logs differ are only counted, on a line of their own, and that is no difference. A value is renamed only to one of the same length, and lower-case hex only to lower-case hex;
one under 8 characters or all digits isn't renamed. Sets are matched after everything else in the case. Where
nothing but sets links some random values to each other, this can report a difference that isn't there, never the
other way round. In a list too long to line up exactly (the items left after the equal start and end, those of one
side times those of the other, over 4 billion) a difference can show as a false `order`.

## Running it

```
python3 -I -B tools/recorder/record.py --code ROOT --fixtures tests/fixtures --out DIR
    [--case GLOB] [--layer NAME] [--jobs N] [--whole] [--time-limit SECONDS] [--any-versions]
```

`ROOT` is a checkout or a frozen image's app folder. The server imported is its; of the rest, the top folder's JSON
files the server reads (`made.ROOT_JSON`), `requirements.txt`, for `demo` and `big` `demo/generate.py`, and the growth
tables where the server finds them ("The layers for what reads the records"). An installed package that differs from a pin there stops the recording before it starts, unless
`--any-versions` says otherwise. `--out` is a new or empty folder. Exit 0: everything recorded; 1: something failed, and its words are in the recording; 2: nothing
recorded. The clock, `db.now()` and `secrets.token_*` are held still
(`still.py`, which also lists every other use of the clock or randomness in `server/`, each with why it can't matter).
A row's version (`"rev"`, `stale.rev`) hashes its sealed body, whose nonce is random, so no other writer can make the
same one: it counts as a random value, each one in `case.json`'s `random` once, and a comparison pairs it like any
other. So is what is hashed from the random key of a medicine of one's own (`own:…`), since no other writer is given
the same key: the tag in a running-low notification's key and the 32 hex digits of its supply's event UID in a
calendar feed. And so is an id of a FHIR export (a `uuid5`) made from a key that is or holds a random value, as of a
family history entry or a medicine of one's own; every other FHIR id is compared as it is. `tempfile`'s names are counted; `secrets.choice`, `randbelow`, `randbits`, `SystemRandom` and `uuid4` raise. No socket
is reached and no name looked up, text recognition is off, `pdf_labs` has a day where it has 10 and 30 seconds, and a
case's process that passes `--time-limit` (1,800 seconds) is stopped and counts as died. It refuses to start a case
whose time zone the system doesn't know, or with a folder of the server's outside the case's work folder.

What the server logs at WARNING or above, in the case's process or one a file is read in, is in `case.json` as
`"logged": [{"logger", "level", "message", "exception"}]` (the message before its arguments are put in; the exception's
type or `null`), only where something was. An ERROR fails the case (`case.json`'s `failed` then holds `"logged"`),
but for the one `jobs.py` logs for a file it rightly refuses (`record.JOB_FAILED` with one of `record.REFUSALS`).
Its traceback, without its message, goes to stderr.

A layer's text past 1 MiB (1,048,576 characters) is written instead, unless `--whole`, as
`{"summarised": {"<section>": {"count": n, "sha256": "…"}}, "sha256": "…", "random": ["…"]}`: a section for each key
of the layer's value (or each the layer names), `count` its items (`null` if it is no array or object), `sha256` of its
own canonical text, `<data>` and final newline included; then the `sha256` of the whole text. Before a text is hashed,
each of the case's random values in it (found as `canon.Randoms` does: 8 characters or more, not all digits, at each
place the longest) is replaced by its number by first appearance in that text, from 1, between two raw U+0001, which
canonical text never holds. `random` is those of the whole text, in that order, for the comparison to pair; where the
two whole texts' `sha256` differ, the lists aren't compared. Two values swapped within one section leave every section's
`sha256` equal, and show only as the whole's. A set holding random values is written sorted by them, so its order, and
these hashes, change with them: a layer shouldn't write one.

### Inside a published image

```
bash tools/recorder/in_image.sh IMAGE@sha256:DIGEST OUT [--phone] [the recorder's arguments]
```

It records the server inside the image (its `/app`, with its own Python and packages) with this checkout's recorder and
fixtures: with `record.py`, or with `--phone`, the phone app's answers with `phone.py`. The image has to be named by its
digest. The container has no network, can write only to `OUT`, `OUT.inputs` and a `/tmp` in memory, sees this checkout
read-only, and runs as the user who runs the script. The exit code is the recorder's, or Docker's own (125 to 127). `OUT`
is as `--out`. `OUT.inputs`, where the start-up cases' folders are kept ("The startup layer"), is made and mounted beside
it (not with `--phone`), and a case whose folder can't be kept fails, here as anywhere. An image has no `.git`, so its
`made.json` names the code by `digest`; a checkout of the same version without its `.git` has the same one, and what the
server logged is then compared too.

**The reference** is what the 0.4.2 image records. `.github/workflows/recorder.yml` records it twice, its phone answers
twice, and a checkout of `v0.4.2` once of each, and compares them, and the image's with the committed copies
(`tests/fixtures/recorded/`, its README); it runs on `rust`, where the recorder, its tests, the
fixtures or the server change. The recordings, the start-up folders and the comparison's words are kept as the run's
`recordings`. Where a start-up case's `before.input.sha256` differs between two of them, `inputs.py A B` names the
members of the two folders that differ, with size, mode and digest.

One thing an image and a checkout say differently: `label` in the answer of `GET /api/me`, which is where the code runs
from. The reference's is `a checkout` (the image has no `CHANGELOG.md` or `.git`, and a case's process isn't given
`SANGUITY_IMAGE_VERSION`; a released server as deployed says `0.4.2`), and a second writer is told it: it is in the
recording, to be answered as it is. A checkout's is `0.4.2-dev`. `compare.py --excuse-label` leaves out a difference
there between those two texts and no other, and says how often. It is for that pair of recordings only, never for one of
the Rust server, which is held to the reference's label.

And one thing they work out differently: the last digits of a growth percentile (`body`, `growth.rows[].pct`), which are
the C library's `erfc`: the image has musl. `--excuse-growth` leaves out a difference of at most four units in the last
place there, and says how many. It is for that pair alone too.

## Over HTTP

`over_http.py` records whole requests and their answers, from the scenes of `scenes/`, and `shapes.py` each route's
body field by field: `scenes/README.md`.

## Adding a case or a layer

Every `.py` file in `cases/` and `layers/` is found by its folder (not one starting `_`); `record.py` stays as it is.
`record.py`, `canon` and the files of `tools/` (`make_samples`) can be imported by name.

A file in `cases/` has `cases(fixtures) -> list[Case(id, zone, instant, load)]` (`from record import Case`). `fixtures`
is `--fixtures`, that is `tests/fixtures`. `id` is a name from the list under Layout, and unique; `zone` the case's `TZ`;
`instant` seconds since the epoch; `load(run)` leaves the profile ready. `cases()` runs before there is a server to
import: a case file imports `server` only inside functions. `load` raising is the case failing: its layers still run.
The demo's `load` must pass `--end` to `demo/generate.py`: that runs in a process of its own, which nothing holds, so
without it the data ends on the real day.

A file in `layers/` has `NAME`, the file's own name, and `record(run) -> value`, a value `canon.dumps` can write (turn
dates and database rows into plain values first), or `None` for nothing. It may have `sections(value) -> {name: value}`,
what a large one is summarised by. Raising is the layer failing; `record.Failed(words, value)` writes `value` all the
same. A layer that has to see the case load may have `watch(run)`, called before `load`; what it returns is called after. A `watch` that raises is its layer's failure alone.

A layer that writes anything (the database, a file in the data folder, the job) **must set `WRITES = True`**. Layers run
after `load`: first those that only read, in the order of their names, then those that write, in the order of theirs.
Each one that writes gets the data folder as `load` left it, at the same path, and a forked process of its own, so no
layer sees another's writes. Each layer's random values are seeded from its name. So `--layer NAME` alone writes the
same file as a full run does; `case.json`'s `random` holds those of the layers that ran.

`run`, one for each case, in a process and data folder of its own:

| | |
|---|---|
| `db` | the open database connection |
| `case` | the case's id |
| `pid` | the profile's id (its name `Fictional`, its `uid` fixed) |
| `uid` | the account's id, its owner |
| `job` | the last upload's job as `jobs.get` gave it after it was saved, or where it stopped; `None` without an upload |
| `before` | that job's reviews before it was saved, in order: one, or two where something was chosen; `[]` without |
| `earlier` | `[{"reviews", "saved"}]`: `before` and `job` of each upload ahead of the last, in order; `[]` for one upload. The review layer writes it as "earlier" |
| `given` | `still.Given`: `given.values`, the random values given out so far |
| `folder` | a copy of the last upload's files as the job read them, zips unpacked; `None` without an upload |

`run.upload(folder)` (a folder's files, or one file) takes them down the path a person's upload takes: uploaded, kept
as the upload route keeps a finished one (an Apple Health export without what isn't to be kept, an export of Sanguity's
without its activity log, and without its cycle records while tracking is off; one that can't be written again is
removed, and the case fails), read;
where the review offers a choice, every name, switch and word offered is chosen and it is read again; then saved. It
returns the job. One that waits for columns to be matched is left waiting. Each upload after a case's first moves the
clock and `db.now()` on by `record.STEP` (60 seconds), so that the newer of two is newer; `case.json`'s `instant` stays
the case's. `run.keep(folder)` uploads and keeps them the same way and returns the upload's id, with nothing read.

## The export layers

The keys of each value, in order:

| Layer | Keys |
|---|---|
| `summary` | `options`, `summary`, `fit`, `filename`, `pdf` |
| `export` | `filename`, `zip` |
| `fhir` | `filename`, `documents`, `zip` |

`zip` is as under Zips.

- `summary` asks for every section the page offers, in the reverse of the order offered; the server's own order is what
  it prints.
- `fhir`: the server writes the documents' files (`documents/<id>/...`) sorted by path, which is by the random id. The
  layer's `documents` is `"by id"` when the zip has them so, each document's files together; their entries are then
  written in the order `bundle.json` first mentions `documents/<id>/`. Otherwise it is `"as written"` and the entries are
  as the zip has them. No document, or one, is `"by id"`. A document `bundle.json` never mentions fails the layer.

A large `export` or `fhir` is summarised by these sections, in this order. `entries` is `[name, permissions, date]` for
each entry of the zip, so that a change there is named.

- `export`: `filename`, `entries`, then for each entry in the zip's order its content under its name, but for
  `data.json`, which is a section `data.json:<key>` for each of its keys, in their order. A name already taken gets `#`
  after it until it is free.
- `fhir`: `filename`, `documents`, `entries`, then for each entry in order its content under its name, but for
  `bundle.json`, which is: a section for each `resourceType` of its `entry` items, named by it, in the order first met
  and holding those items (`fullUrl` and `resource`); `bundle`, an object of its other keys; and `order`, the
  `resourceType` of every item.

A large `choices` is split too: `summary 0` and `summary 1`; for each FHIR half `fhir <n>: parts` and then
`fhir <n>: <section>` as for `fhir`; `without`; `editor summary`; and `editor export: <section>` as for `export`.

## The layers for what reads the records

`cases/readers.py` (`made/readers`: two accounts, preps with an Only me item of each, a share link, scanned text) and
`cases/child.py` (`made/child`, `made/child-boy`: born early, weights at the ages where the growth charts change;
`made/child-young`: the far ends of the charts) fill them. Each only reads, and is `null` where it has nothing to record; what each call is given is in its file.

| Layer | What it records | Keys |
|---|---|---|
| `prep` | visit prep as the owner and an editor see it | `people`: `role`, `today`, `view`, `candidates`, `offers`, `print` |
| `share` | made-up links with everything ticked, without Insurance cards, each long section in full, with a date range, with chosen labs; the links kept | `made`, `kept` |
| `home` | Household, what's waiting, What's new, import history | `day`, `household`, `running_low`, `opens_first`, `look`, `news`, `imports`, `history` |
| `body` | the watch summary as read and as the page is given it, cycle records, growth percentiles with the growth tables, whose hash it holds, and without them | `watch`, `left`, `page`, `cycle`, `tables`, `growth`, `without tables` |
| `texts` | the explanations and lab pages (`made/readers` alone), the condition presets for the profile (in full there and in the child cases, else a hash), what its problems suggest | `explanations`, `pages`, `first names`, `offer`, `suggestions` |
| `charts` | the lab series ready to draw, as each owner and editor sees them | a list of `role`, `zone`, `units`, `series` |
| `search` | the documents' searches, rules and suggestions | `queries`, `names`, `rules`, `kept`, `suggested` |

Outside `made/readers` and the child cases `offer` is a hash the layer makes itself, so a difference there shows only as
another hash, and `--whole` doesn't expand it. Look first at `offer` in those cases, where it is in full; a difference in
another case alone comes from that profile's data (its `assembled` and `rows`, and `suggestions`).

Two orders are not the server's, since its own isn't fixed: the `names` of `texts`' two indexes are sorted (they come in
a set's order, but for each explanation's first, which `first names` holds), and `search` lists documents in the order
they were added. A growth percentile is a raw float whose last digits depend on the machine's maths library: comparing
the image's recording with a checkout's will show whether that matters.

A child's `body` fails where the growth tables can't be read. They are `www/js/growth-lms.json`, found where the server
looks for the page's files (`config.www_path`): `ROOT`'s `www/`, in the image `/usr/share/nginx/html`.

## Choices and the other files

Cases: `made/choices` (something for every part of the FHIR export, private items the reader must not get, uploads that
must not go out as they are, `made/cycle`'s health export kept and not read, a waiting payments file, documents, payments, an editor, a saved emergency card),
`made/cycle` (cycle tracking on, nothing owed, a health export with cycle records and what else is private) and
`made/cycle-off` (the same, turned off and nothing deleted yet). Each layer is
`null` where it has nothing to record; the request behind each value is in its file.

| Layer | Recorded where | Keys |
|---|---|---|
| `choices` | the profile has an editor beside its owner | `summary` (some conditions left out, then all), `fhir` (every other part, then the rest; each `parts` and the FHIR layer's keys), `without` (for each part, how many of each resource type, and of files, go with it alone), `editor` (`summary`, `export`) |
| `cycle` | cycle tracking is on, or records it brought are still there | `summary` (without the section), `export` (ticked), `documents` and `fhir` (ticked) |
| `emergency` | a card is saved, or there is something to suggest | `suggestions`, `gone`, `view`, `version`; with a saved card `pdfs` (letter page, A4 page, letter wallet; the QR code is a made-up 21 by 21 matrix) and `image` |
| `labday` | a day has results | `days`: the day with the most results (the latest of those), as it opens, with 3 of its labs and 2 others over 6 months, and with all of its labs over everything |
| `download` | the profile has documents | `disposition`, `zip`: all of them; `asked`: three out of the list's order (`documents`, `disposition`, `zip`) |
| `tax` | there is a payment | `years`, newest first: `preview`, `filename`, `zip` |
| `tokens` | there is a share link or calendar feed | `[{token, hash}]`: what is kept of two made-up tokens (`security.token_hash`) |

## The phone app's answers

`phone.py` records what the engine answers in phone mode, apart from `record.py`:

```
python3 -I -B tools/recorder/phone.py --code ROOT --fixtures tests/fixtures --out DIR [--case GLOB]... [--jobs N]
    [--any-versions] [--replay RECORDING]
```

`DIR` is a recording as above (`compare.py` reads it), its cases `phone/<name>` (`cases/phone.py`), each with `rows.json`,
`requests.json` and `end.json`. A case runs with the app started as on a phone (no sign-in, the one built-in person, imports and the
reading of words only where a step says), the clock at `case.json`'s `instant`, its zone the process's. Neither file is
summed up: one past 1 MiB fails its case. The clock moves a minute on before a request that may write.

`rows.json` is the database and the profiles' files before the first request: the rows layer's reading of every row of
every table (all profiles), by row, plus `meta` as `[{"k", "sealed", "v"}]` and `sqlite_sequence`; `files` are those
under `profiles/` and `watch/` of the data folder, `[{"path", "sealed", "base64"}]`, `path` from the data folder. A
writer starting from it puts the rows in, seals what was sealed (`atrest.FIELDS`, `meta`'s `sealed`, a file's), and
writes JSON columns as text. A row a
`rows` step holds again with the same value must keep its sealed bytes: a schedule line's version (`was`) is a hash of
the body as stored, so sealing it anew changes it, and a correct save is then answered 409.

`requests.json` is a list of steps, in order. A request is `{"method", "path", "body", "status", "answer",
"reminders"}`, made by the app (`x-sanguity: 1`, `content-type: application/json`); `reminders` is what
`phone_reminders.coming` gives after it, or `null` where that is what it gave after the request before. An answer that
isn't JSON is the bytes mark, with `type`, its content type. A request that hands a file over (an export, a document's
copy, a backup) also holds `handed`, the file read back: an export through `canon.zipped`, a copy's hash, a backup opened
with the password it was given. What isn't a request:

| Step | What it is |
|---|---|
| `{"rows": {…}}` | something changed the data beside the requests: each table given now holds just this; `files` given were written, those in `gone` removed |
| `{"work": "jobs"}` | each queued import is read or saved, the oldest first |
| `{"words": {width: text}}` | the documents' words are read now; `text` is what a picture that wide holds |
| `{"leave": {"folder", "files"}}` | files (base64) left in the app's temporary folder, as `folder/0`, `folder/1`, … |
| `{"clock": instant}`, `{"zone": name}` | the clock, or the phone's zone, from here on |
| `{"fault": name, "on": bool}` | a condition begins or ends (`phone.FAULTS`: an export that stops or has no room, a reader that is busy, …) |
| `{"spoil": [table, column, pid], "mend": bool}` | the profile's first value there no longer opens, or does again |
| `{"damage": path}` | a kept file's (or a folder's only file's) last three bytes are changed |
| `{"carry": name}` | the file the app made is put among those to add |
| `{"look": {"password"}}` | the host opens that backup; `answer`, or `refused` |

`end.json` is what the case left: per table the rows `new` and `gone` against what `rows.json` and the `rows` steps last
said, the files likewise (`same`, `damaged`, their text or hash), `folders` left empty by a removed profile, and what stays
in the `temporary` folder. So what no answer shows is compared too.

Two writers may differ in these, which are written as marks: a saved backup's `held` digests (of rows as stored, sealed
values among them) and the hash in a review's `stamp` of what hangs on a medication (rows as stored, made keys among
them). A damaged file or a value spoiled on purpose is only said to be so. The undo note's `rows` are sorted by table:
their order is a Python set's.

`--replay` records `RECORDING`'s cases again from `rows.json` and `requests.json` alone, in new databases and with other random values:
what a second writer does, and `compare.py` of the two says `same`. It puts a random value it drew where the recorded
request holds the recording's, and lists the recording's `random` values with its own. A recording is not trusted: a
file in it larger than 1 MiB, or a path or file name in its rows that leads out of the data folder, fails the case.

`case.json`'s `failed` holds `logged` where the server logs an ERROR, but for those `cases/phone.py` names (`EXPECTED`),
which its cases cause on purpose.

## What each action writes

`acts.py` records what a write does, apart from `record.py`:

```
python3 -I -B tools/recorder/acts.py --code ROOT --fixtures tests/fixtures --out DIR --area NAME [--case GLOB]
    [--jobs N] [--any-versions] [--lines DIR]
```

The cases of area NAME are `cases/acts_<NAME>.py`'s, and `DIR` is a recording as above (`compare.py` reads it), its
cases `acts/<name>`, each with `rows.json`, `acts.json` and `case.json`. A case runs with the server, not in phone mode,
on a new data folder: a profile and five accounts, each signed in: `owner` (`recorder`), `editor` and `viewer` (members),
`none` (not a member) and `admin` (an admin, not a member). `rows.json` is what the rows layer writes of the profile
before the first step. Neither file is summed up: one past 1 MiB fails its case.

The files of every area have one form: the canonical form above without its spacing, `acts.json` with each step on a
line of its own (`canon.tight`, which `compare.py` reads as well), and `case.json`'s `random` only the values the files
hold. What a step leaves out is said below, and the hash of the whole stands beside it.

The clock moves a minute on before each step that may write, and a sign-in counts as fresh for 5 minutes: a long case
that does what asks for a fresh one first moves the clock on by more than a minute, `s.clock(s.instant + 61)`, from which
every sign-in is as new.

`acts.json` is a list of steps, in order. A request is `{"by", "method", "path", "body", "status", "answer",
"answer_headers", "rows", "files"}`: `by` one of the five, or `null` signed out; `body` the JSON sent, `null` for none,
`{"base64"}` for bytes, or `{"parts": [[base64, times], …]}` for long repetitive ones; `headers`, where given, are sent
besides the usual ones (`null`: not sent). `peer`, where given, is the address the request came through, as
`python -m server` keeps it.

`answer` is the JSON read, a zip's entries (`{"entries"}`, as a phone export's) or else the bytes mark, as its
`content-type` says.

Waiting for you's day (`look.py` asks the machine's) is the case's instant's, in its time zone, as in the reads.

Where an answer carries `records`, they and the `x-records-rev` header are the profile's page as the database has it
after the step: the recorder drops what it keeps (`records.forget()`), puts the page together again and fails the case
where either differs. A test of a second writer does the same: it forgets what it keeps, puts the page together from its
own database and compares the whole `records` value and the header (`keys_of` and the recording's random values aren't
enough for that).

These are written short, each with `sha`, the hash of the whole:

| Written | Where |
|---|---|
| `{"list_of": how many, "sha", "first": [3], "last": [3]}` | a list longer than 60: in an answer once a `fill` has copied a row or the case said `s.short()`, and in a step's `rows` after `s.short()` |
| `"records": {"keys_of": [...], "sha"}` | the records an answer carries, in a case that sets `s.by_keys`: they are put together from the rows, which the steps hold |
| `"answer": {"brief": kept, "sha"}` | an answer of which a case keeps a part (`s.brief(kept)`) |
| `"answer": {"bytes": how many, "sha"}` | the emergency card as a PDF |

`sha` is the SHA-256, in hex, of these bytes: the whole (the list, the `records` value or the answer) in the canonical
form, its closing newline included, ASCII; the work folder written `<data>`; then each random value replaced by U+0001,
its number, U+0001, numbered from 1 by first appearance in that text. The random values are those the writer drew or
learnt in the case, of 8 characters or more and not all digits; where two start at one place, the longest. A list in a
step's `rows` is hashed as the step would hold it whole: the `new`, `gone` or `changed` list, its rows short as below.
A Rust test makes the same from its own answer and rows and its own random values. An answer is read and written again
before it is hashed or kept, so a repeated key or another spelling of a number in it isn't seen.

`answer_headers` are all the answer's headers but those below. A usual header that an answer doesn't send is `null`.

| Left out | Why |
|---|---|
| a usual header with its usual value (`acts.USUAL`: `cache-control`, `content-disposition`, `referrer-policy`, `x-content-type-options`, `x-frame-options`, `x-robots-tag`) | nearly every answer of the API carries them |
| `content-length` | it says no more than the answer, and counts how the writer spaced its JSON |
| `date` | the server's own clock, which the app doesn't set |
| a cookie's value | it is the sign-in; `set-cookie` is a list of `name=*; attributes` |

What isn't a request:

| Step | What it is |
|---|---|
| `{"clock": instant}` | the clock from here on; nobody is signed out by it |
| `{"do": name, "rows", "files"}` | a change made beside the requests (`jobs`: each queued job run) |
| `{"fill": table, "of": id, "times": n}` | `n` copies of row `id` of `table`, each with an id of its own, to reach a limit |

`rows` is `{table: {"new"?, "gone"?, "changed"?}}`, every table of the database that the rows layer records and `meta`
and `sqlite_sequence` (as `phone.py`'s), sealed values opened. In a table whose rows have an `id`, a row that is still
there is `{"id", and each column that changed}` in `changed`, a row put in is whole in `new`, and a row removed is its
`id` alone in `gone`; a column that is there no longer leaves its row `{"id"}` alone. The row as it was is in
`rows.json` or an earlier step. In a table without `id`, a changed row is one of `new` and one of `gone`, each whole.
`files` are those of the whole
data folder, but files named as the database is (in any folder: a restore sets one aside), `keys/`, `tmp/` and the
recorder's own, written (`{"path", "sealed", "base64"}`) or
removed (`{"path", "gone": true}`), in the order the step's rows mention them. `unwatched`, where given, names what
changed of what `rows` leaves out: a table (`sessions`), or a column (`users.pw_hash`). A refused request has `rows` and
`files` empty and `unwatched` at most `sessions`, but those the case file names. What a request says of an item it read earlier (its
version, `was`; a document's id in `links` or a path) is the recording's random value: a second writer puts its own in
the same place, as `phone.py --replay` does.

The imports' cases (`acts_imports.py`) have steps of their own: `{"do": "stop.<where>"}` runs the queued job until the
app stops there, `start` is what the next start does of uploads, jobs and cycle records, `read_results` starts a
stored document's scanned read and `manage.import` loads an export on the command line. Beside them,
`{"fault": name, "on": bool}` is a disk that is full or a page's picture that can't be had, `{"limits": {name: value}}`
the server's settings from there on (`MB`: the bytes a megabyte of them is), `{"ocr.layout": got}` what text
recognition says of the page (`{"as"}`: an earlier one's, less what it says), and `{"archive": base64}` the zip the next
step loads (`{"refused"}` after it: what the load said). `upload` is an upload made ready in one step, by the editor, and
`upload.queued` one queued as well: its files and their names are the step's. Notes beside a step say what was changed
for it (`damaged`, `review`, `left`) or what was there after it (`temporary`: what a start left of a zip's copy).

They also have `setup.build` and `load_build` (a setup build written, then loaded), `review.earlier` (a waiting
review as an earlier version kept it) and `halfway` (what a stop leaves in the uploads' folders). Cycle tracking's cases
(`acts_cycle.py`) have `upload` (an upload of `{"upload"}`'s files made in one step), `receiver` (the receiver writes
its file), `stop.switched` and `stop.deleted` (the switch, or a deletion, saved and nothing after it) and `damage`; the
restore's (`acts_restore.py`) have `backup`, `restore` (with `{"restored"}`: what it says), `restore.no-database`,
`sign_in`, `setting`, `rule` (two-factor sign-in asked of everyone) and `access.changed` (`{"changed"}`: what), with
`{"build_file"}` after a restore. The medications' cases put a setting by a step, `the editor's <key> is <value>`.

Adding an area is `cases/acts_<name>.py` and its recording, committed in `tests/fixtures/recorded/acts/<name>/`. The
file has `cases(fixtures)` returning `[]` (`record.py`'s), `acts_cases() -> [("acts/<id>", zone, instant, play)]`,
`MODULES` (the modules of `server/` whose every `raise` the cases reach), `ROUTES` (the `routes_<name>.py` whose writing
routes the owner, an editor, a viewer and someone not shared with each try: each POST, PUT, PATCH and DELETE, and a
GET that logs or saves) and `UNREACHED` (`{why: (the lines no case reaches,)}`), which `tests/test_recorder_acts.py`
holds them to. All the writing routes of a `routes_<x>.py` are tried within one area, so two case files can't share one.
`WHOLE`, if there, is `{case: ((method, path pattern),)}`: the requests whose answer stays whole where `brief()` is
asked of it, so that each route's answer is whole once. An entry no request takes fails the case, and one for a case
that isn't there stops the recorder.
`REFUSED_WRITES`, if there, is `((status, path pattern, why),)`: the refused requests that write all the same. `play(s)`:

```python
def dose(s):
    s.records(made_up_data)                                     # before the first step
    body = {"name": "Examplol"}
    s.ask("viewer", "POST", "medications", body, want=403)      # a path without "/" is the profile's
    s.ask("editor", "POST", "medications", body, want=201)      # returns the answer
```

`s.meanwhile("editor", "viewer")` changes that person's role (with no second word, takes their access away) as the
next write transaction begins of a request that was let in. `s.ask(..., peer="10.9.9.9")` is a request that came
through that address.

## Open

For recording someone's own files, which only made-up fixtures are so far:

- the `read` layer calls every importer in the recorder's own process, without the sandbox's limits on memory and time;
- `record.py` has no way to say a recording is private; `made.write(..., private=True)` does.
- a recording of someone's own files would hold a connection's tokens and link tokens (`rows.json` opens them).

## The startup layer

`startup.json` is `null` but for the `startup/` cases (`cases/startup.py`, which says what each folder is). There it is
what `main.lifespan` does to a data folder of the case's own, started (up to where it would serve, no worker running) and
then started once more, each time in a new process with `umask 022`. The case's own profile stays empty, so its other
layers say nothing of the folder.

`before` is the folder as built: `input` (below), `ready` (the row `ready_for_0.5.0` parsed, its text where it isn't
JSON, and the line a person is given for it; `null` without one), `version` (what `python -m server.manage version`
prints, the code's label as `<version>`, and beside it), `schema`, `sql`, `tables` and `files`. `first` and `second`
are what each start did:

| Key | What |
|---|---|
| `refused` | `null`, or `{"type", "words"}` of what stopped the start |
| `said`, `logged` | the lines it printed, and what it logged at WARNING or above |
| `notes`, `stands` | what each repair noted (`repairs.py`: `owed`, `left`), and `ready.look`; `null` where refused |
| `repaired` | the repairs of `ready.REPAIRS` during whose steps a row or a file changed, a mark among them |
| `ready`, `version` | as in `before`; `ready` is always `{"row", "words"}`, both `null` without a row |
| `untouched` | whether every stored byte and mode is as before the start, the database's file among them, `tmp/` aside |
| `sql` | `{}`, or `{"removed": [[type, name]], "new": [[type, name, table, sql]]}` of tables, indexes and triggers |
| `tables` | only what changed: `{table: {"columns"?, "removed": [keys], "rows": [new and changed]}}` |
| `rewritten` | rows stored anew that open to the same values (`"table key"`) |
| `files` | `made`, `removed`, `moved` (`[from, to]`), `changed` (content or mode), `rewritten` |

A row is `{"key", "values", "sealed"}`: the key its primary key's values joined by `|` (else its place), `sealed` the
columns that hold something sealed. A file is `[name, entry]`, the entry always with its `mode` (`"600"`): `{"sealed",
"sha256"}`, the hash of its opened content with each random value numbered; `{"folder": true}` with a name ending `/`
(`.` is the data folder); only the mode for `app.lock` and the database's files, there or not; and for a file under
`tmp/`, `readable` (not sealed, and the made-up records' words are in it) and `database` (an SQLite file).
`{"unreadable": true}` stands where a value or file can't be opened, in the cases that plant one; anywhere else it
fails the layer. `news_seen.at` filled by a schema step's own clock is `<now>`. A path into the data folder is
`<install>`.

### The folders, for the other side

A recording also writes each case's folder as built, its key with it, to `<out>.inputs/<name>.tar.gz`, beside the
recording and no part of it (`compare.py` reads JSON only). Made-up records and keys of this tool's own; none of it is
in the repository. A case whose folder can't be written there fails, and `record.py` doesn't start where `<out>.inputs`
holds something already. A case is built and started under `/tmp/sanguity-recorder-startup`, removed afterwards; killing
its process leaves its made-up data and key there until that case is next recorded. `before.input.sha256` is the hash of
the tar inside the gzip, the same at every making: in it a database's header doesn't say which SQLite wrote it (bytes 96
to 99 are zero), and a database file listed in `files` is hashed without them too. A test of another build:

1. makes them: `record.py --code … --out DIR --case 'startup/*' --layer startup` (`DIR.inputs/`);
2. unpacks one into `/tmp/sanguity-recorder-startup/<name>/data`, that path exactly (the database holds paths into it),
   keeping the modes (`tar -xpzf`), the folder itself 0700;
3. starts on it with `umask 022`, `TMPDIR=<data>/tmp`, the folders `record._env` sets (`SANGUITY_DATA=<data>`,
   `SANGUITY_KEY_FILE=<data>/keys/data_key` and the rest) and what `before.input.env` names, and nothing else;
4. holds what is then there against `first`, starts again, and holds that against `second`. The clock of the recording
   is the case's instant, and random values differ, so the comparison is of opened values, as here.

### Not covered

- A stop part-way through a schema step. The other side's test: on `old-0.2.0`, kill the start inside and between
  steps; the database must be left at a whole step (`user_version` with that step's tables), and the next start must
  end at this recording's `first`.
- Two starts at once. Its test: two processes on one `old-0.2.0` folder; each step runs once, neither fails on the
  other's lock, and the folder ends at `first`.
- A read-only folder, a full disk, and a first start on an empty folder.

## The folder layer

`folder.json` is `null` but for the `folder/` cases (`cases/folder.py`, which says what each folder is): what a whole data
folder is, after processes of its own have built and started it at a fixed path under `/tmp/sanguity-recorder-folder`,
that path as `<install>` (but in `texts`, whose stored values and opened ones have to stay each other's). The folder is
written to `<out>.inputs/folder/<name>/folder.tar.gz`, no part of the recording. A table of the database that the layer's
two lists don't name stops the case, as does a sealed column nothing wrote.

`layers/folder.py --collect OUT DEST CODE` writes a recording's folder cases into `DEST` as
`crates/store/tests/data/recorded/` keeps them, with `commits.tsv` (`commits.py`: every place the server at `CODE` opens
a transaction); that folder's `README.md` says what each file holds. `layers/folder.py --compare ONE TWO` says which files
of two such copies differ. The workflow collects from the image's recording, fails where that differs from the
repository's copies, and times the server on ten years of records (`measure.py`, five runs, the median).

`commits.tsv` is read from the source, so its columns are what the source's text says, not what a run does:

- `tables`: `call:<name>` is a call of a parameter or a local value, whose writes aren't known; `?` a table named from a
  variable. Not followed: a method or an attribute of a value, a function taken from a table, a database trigger's
  writes, rows an `INSERT OR REPLACE` displaces, and SQL built where the table's name isn't written out. A delete counts
  the tables the schema's foreign keys take along, whether or not any row points at it; a branch counts whether or not
  it runs.
- `files`, `files_after`: calls by name (`os`, `shutil`, `crypto`), not the file each one touches.
- Not commit points here: a statement that writes outside a transaction (SQLite commits it on its own), and
  `db.upgrade`'s own `BEGIN` for the schema steps.

## The matching layer

`matching.json` is one object for each review the case's uploads went through before they were saved, in order, or
`null` without one (the demo and `big` upload nothing). A review is made again where one is read again with a choice,
and where the records changed under a waiting one; one decided row by row (`jobs.decide`, a scan's) isn't looked on at.

The `matching/` cases (`cases/matching.py`) are small and recorded whole, rules of a review each with what it matches
and what it doesn't: a second writer is held to these. Not among them: which of several candidates is offered,
suggestions told apart by the code the list gives a name, vitals not being asked about, and a series asked about again
when a review is made anew (`labmap.plan`'s `keep`). A large one (`together`) is summed up by review and
part (`12 rows`, `12 plan.find`), which only checks its hashes.

| Key | What |
|---|---|
| `rows` | the rows layer's value when the review was made |
| `parsed` | what the importer gave, as the waiting preview holds it: `importer`, `data`, `watch`, `paths` (the files read), `people`; `keep` where series asked about before are asked about again |
| `answers` | what was sent back for this review, each only where given: `keep`, `labs`, `same`, `units` (saved), or `choose`, `columns`, `dates`, `money_out`, `match_again` (read again); `{}` saved with none, `null` nothing sent |
| `plan` | `labmap` (`labmap.plan`'s); `labs` and `units` as `unitreview.plan` leaves them; `find` (`preview.find`'s); `possible` (`crossmatch.for_preview`'s, whole, with `key` and `other_key`); `report`, what the page is given, without `stamp` and `stamp_rev`, with `corrected_here.py`'s `corrects` and `schedules`; and once saved, `saved`: the `names`, `units` and `find` that the answers made |

A set is written as a sorted list and a tuple key as its parts joined by `|`.

## The steps and page layers

`steps.json` is what `records.assemble` passes from step to step: the layer wraps the functions `records._assemble`
calls (`layers/steps.py`, `STEPS`), so a second writer can hold each step of its own against it. It is `{step: {"in":
{…}, "out": {…}}}`, the steps in this order, one that didn't run left out: `merged`, `series`, `panels`, `visits`,
`edits`, `same`, `apart`, `costs`, `catalogue`, `conditions`, `appeals`, `medications`, `family`, `labnames`, `units`.

**The records** a step is compared over are all that assembly holds at it, by top-level key, whatever part of them its
function is given: what the imports' metadata adds (`merged` builds it, `imports` follows), then `events`, `details`,
`labs` (from `panels` on) and `costs`, read from the rows; from `edits` on they are one object, the one
`assembled.json` is. They are compared once before a step's first function and once after its last (a step of several
functions, or `merged` with one call an import, is one step).

- `in` holds the parts that aren't as the step before left them: what assembly itself did between the two, such as
  sorting, dropping what was kept for a step, or adding the journal.
- `out` holds the parts the step changed. For `medications`, `family`, `conditions` and `labnames` that is the records
  once assembly has put the function's result into them (`familyHistory` is taken out first and put back last; a list
  with nothing in it isn't put in).
- The parts are in the records' own top-level order as they are then; after them come the parts that are gone, `null`,
  in the order they had.
- A part changed and then changed back within a step isn't written; one changed only in the order of its keys or items
  is, as that order counts.
- `units`' `out` is all that assembly gives, not only what changed: `assembled.json` with `_labIds`, `_docKeys`,
  `_docMade` and `_docLinks`, which `assemble` takes out. `_docMade` and `_docLinks` are written with their documents
  in `_docKeys`' order, everywhere in this layer.
- What a step is given or leaves besides the records comes after the parts: in `in`, `metas` (merged's, one for each
  import, in their order), `saved` (series: the series as stored), `apart` and `hidden` (same), `payImps` (costs); in
  `out`, `refiled` and `joined` (series).

A large one is summarised like any layer, a hash for each step.

`page.json` is `{"page", "details", "documents", "journal"}`: the data of `records.page`; `records.details` asked for
one record, the first by id whose details the page doesn't come with, else the first with details, of the first 500 ids
(`records.DETAILS_MAX`);
`documents.listing`; and `records.journal_page`, `null` without journal entries or a watch's records. `page` and
`details` are `null` where nothing was ever imported.

The server lists documents newest first, those of one day by their id, which is random. Where one day's are sorted so,
`documents` has `"ties": "by id"` after `docs`, and they are written in the order of their first records (`events`'
first); otherwise `"as written"`, as listed. `ties` is absent where there is no document.

## The sender layer

`sender.json` is `null` but for `made/sender*` (`cases/sender.py`): there it is what `notify.run_queued` did with rows
already made, step by step, `notify.send` replaced by a stand-in that answers as the step says; nothing is sent. The
other writer needs the steps of `cases/sender.py` and replays them: `sender.json` can't be worked out from
`rows.json`.

## The rows layer, and raw and assembled

`raw.json` and `assembled.json` are `records.assemble(db, pid, raw=True)` and `records.assemble(db, pid)`: the records
as imported (what Export everything starts from) and as the page reads them.

`rows.json` is the snapshot they, and every later layer, can be worked out from: the other writer reads it instead of
importing anything. It is an object with a key for each table, in the order of their names, then `cycle_owed` and
`files`. A table's value is its rows, in the order given below, each `{column: value}` in the columns' order; a table with no row
of the profile's is `[]`. A sealed value (`atrest.FIELDS`) is opened; a column that holds JSON is parsed
(`layers/rows.py` lists them, in `JSON`), and so are the sealed values inside `sync_removed.row`. A stored JSON `null`
is `{"~null": "json"}` (in the file's text `{"~~null": "json"}`, as any key beginning `~`), so that it differs from a
column that holds nothing, `null`. Any other column is what the database holds. The layer fails, naming the table and
column, at a sealed value that `atrest.FIELDS` doesn't name or that can't be opened, at a value that should be JSON and
isn't, at a text that isn't sealed in a column `atrest.FIELDS` names, at bytes, at a table it doesn't know to be a profile's or not, and at a column of `users` it neither records
nor leaves out.

**Order.** No random value decides an order, so two recordings of one case list the same things in the same order.

- A table's rows are by primary key. A key that is text may be a random id or a hash: `documents` and `connect_pending`
  rows are in the order they were added, `document_text` rows in the order their documents were added, and
  `upload_files` and `notify_optins` are by their key, whose text is a keyed hash of the upload's number and the file's
  name, or a fixed word. The layer
  fails at any other table with text in its key.
- `files` begins with those the tables mention, in the order of the first mention: read every text in `rows.json`'s
  tables, tables in the order of their names, rows, columns and what is inside a value as written; a file is mentioned by
  a text that is its whole path or its name. The files none mentions come after. Among equals (none mentioned, or two
  mentioned first by the same name) the order is by the path, as written, with every random value in it replaced by `*`:
  every value of `case.json`'s `random` of 8 characters or more, the longest first. Two files that this leaves equal are
  an error.

- Every table with a `profile_id` has its rows of this profile.
- `profiles`: the profile's own row. `users`: its members, and every account a column of these rows names (who made or
  changed something), members or not any more: `id, username, is_admin, disabled, created` only.
- `document_text`, `upload_files`, `sync_changes`, `sync_removed`: the rows that belong to the profile's documents,
  uploads and imports. `notify_topics`: its members'.
- `settings`: the profile's, its members' own (their time zone and the like), the time zone of whoever corrected
  something of it, and the server's. `labmaps`: the
  profile's and those for every profile.
- `cycle_owed`: whether the app still owes this profile a deletion of cycle records (`meta`).
- files are checked too: one stored plain, which the server's readers would take as it is, fails the layer, naming its
  table and path; an original document kept outside the profile's folder is as it came.
- `files`: `[{"path", "content"}]`: every file in the profile's folder (documents, uploads, photos, the watch
  data), and, kept outside it, the watch file, the ECG samples beside it, `cycle.json`, and any document with the
  pictures and stylesheets an HTML one links to. The watch data's `.json` files are parsed; any other file is
  `{"base64": "…"}` of its opened bytes, ECG samples (`.json.gz`) among them.

Left out: who can sign in and how (`sessions`, `devices`, `passkeys`, `recovery_codes`, `signin_failures`,
`oidc_identities`, and of `users` `pw_hash`, `must_change_pw`, `totp_secret`, `totp_pending`, `totp_last_step`,
`totp_fails`, `pw_short`, `webauthn_handle`, `temp_pw_expires`), and the server's own set-up and upkeep
(`smart_clients`, `backup_runs`, `offsite_copies`, `offsite_runs`, `update_runs`, and all of `meta` but what
`cycle_owed` says). The keyed hashes in the rows (`key_hash`, `target` and the like) are made with `record.py`'s
`PEPPER`. `webauthn_handle`, which is no password or second step, is left out because it is the random name a passkey
knows the account by, used only to sign in, and no layer signs in.

**Starting from `rows.json`.** A writer that starts from it lists as `random` in its `case.json` the recorded `random`
values without the `rev`s of `raw.json` and `assembled.json` (it copies those values, and `compare.py` needs them listed
on both sides), plus its own `rev`s. Listed so, two copied ids swapped can pass as a renaming: to see that, give
`compare.py` the `rev`s alone on each side, as `tests/test_recorder_rows.py` does. Two `rev`s swapped, or a `rev` that
stays the same when its row changes, can't be seen in these layers either way; the keys recording covers `stale.rev`.

`made/former` (`cases/former.py`) a date corrected by someone no longer a member, whose time zone it is read in.
`made/person` fills the tables a person fills by hand, and `made/tables` (`cases/tables.py`) a connected source and
what its pulls kept, text read from documents, undone imports, share links, calendar feeds, where Latest was left,
contacts made outside and a waiting upload. The `made/reminders*` and `made/sender*` cases fill `notify_optins`,
`notify_sent` and `notify_topics` (who wants push messages, which were sent and where to). One table has no row in any
case, so how it is recorded is unproven: `connect_pending` (made only by starting a sign-in, which asks the source; no
export reads it).

## The importers' calls (calls.py)

```
python3 -B tools/recorder/calls.py capture --code ROOT [--packs DIR] [--tests FILE...]
python3 -I -B tools/recorder/calls.py --code ROOT [--fixtures DIR] --out DIR [--packs DIR]
python3 -I -B tools/recorder/calls.py unpack --out DIR [--packs DIR] [--fixtures DIR] [--only GLOB] [--leave-failed]
```

`tests/fixtures/calls/` holds what each importer but `csv` (the section above), `importers.read`, and the functions of
`ecg`, `ocr_lines` and the photo stripping were asked, each call with 0.4.2's answer. All of it is made up.

- `capture` runs the importer tests with those functions noted, writes each different input once, adds the cases made
  from the fixtures and from `importer_cases/`, and answers every case with `ROOT`'s code. It needs
  `requirements-dev.txt`. The tests run from a copy of the files git tracks, four files at a time, with the system's
  randomness seeded, folders listed by name and zip and gzip times at `now`, so two captures of the same code are the
  same. A file a test hands over from `__pycache__` or as `.pyc` isn't noted. Nothing is written, and the exit is 2,
  where a test fails or a noted function ends with no case. A call that can't be written down is counted, printed and
  kept in the manifest. Run it after a test or `importer_cases/` changes. With `--tests` it notes those files alone.
- With no word, the packs are held to their manifest and every case is answered again and compared: `same`, or what
  differs. It needs the server's packages alone, so the workflow runs it in the image
  (`in_image.sh IMAGE@sha256:DIGEST OUT --calls`).
- `unpack` writes the cases that have an answer as a recording: `OUT/made.json`, `OUT/<case>/` (`request.json`,
  `answer.json`, `case.json`), the upload's files in `OUT.inputs/<case>/` and byte arguments in `OUT.args/<case>/`.
  A `:` in an id is `@` in its folder.

**Reading an unpacked case.** Take the upload's files from `request.files`, in that order: never walk the folder. A
name that is a plain relative path is the file's path under `OUT.inputs/<case>/`; any other is written as `_<its place
in request.files>`, counted from 0. A listed file that isn't there is a file that is missing. A byte argument is
`{"~file": name}`, the file of that name under `OUT.args/<case>/`.

**Values.** In a pack's `request` and in `request.json` alike, a value JSON can't hold is an object of one `~` key:
`~tuple`, `~set`, `~dict` (pairs), `~float` (`"inf"`, `"-inf"`, `"nan"`), `~blob` (a blob's SHA-256; `~file` once
unpacked), `~xml` (an element's text), `~fn` (`module:name` of a function of `server.`), `~large` (`{"size",
"sha256"}` of an argument too large to keep). A key of the data's own that begins with `~` has one more `~`, as in the
canonical form.

**Failed.** Where what was raised isn't a refusal (`ValueError`), the case is `"failed"`, in its `case.json` too.
`compare.py` never calls a failed case the same (exit 2), so compare what `--leave-failed` unpacks and hold the failed
cases to their words apart.

**Packs.** `<name>.<n>.jsonl.xz`, xz-compressed JSON lines, no file of 1 MB or more.

- `blobs`: files' and byte arguments' bytes, `{"blob": SHA-256, "text" or "base64"}`.
- `manifest`: `{"made"}` (the fixtures' cases are among them); `{"pack", "cases": number}` for each pack;
  `{"case", "sha256"}` for each case, the digest of its request, files, answer and failed; `{"dropped": function,
  "reason", "count"}`.
- Every other line is a case: `{"case", "from", "request", "files", "answer", "failed"}`.

- `from`: `tests`, or `made`: a fixture upload whole, each of its files up to 64 KB cut at 20 places, with a byte
  changed at 20 and (XML) in UTF-16 and windows-1252, and hand-written files; seeded. Apple Health's are asked with the
  cycle setting off and on (`,cycle`), and those of the importers that ask whether they are on the phone in both
  editions (`,phone`). `ecg`'s are Health Auto Export uploads.
- An id with `+` follows from another case: every `read` is asked in the other edition too (`+server`, `+phone`), and a
  made payments file that was read is asked again with everything it offered chosen (`+all`, OFX with a made-up
  account key).
- `files`: `{name: {"blob"} | {"fixture": path under tests/fixtures, and "cut": length, "byte": [offset, value] or
  "encoding"} | {"size", "sha256"} | null}`; `null` is a file that isn't there. A file past 256 KB, or files past 1 MB
  together, are `size` and `sha256` alone. A case with one, or with a `~large` argument, has no `answer`.
- `request`: `importer`, `files`, `call`, `args` (the call's other arguments), `edition`, `reported` (the names kept as
  reported around the call; `read`'s own argument is in `args`), and for an importer or `read` the fields of
  `importer.py`'s request and `now`, `cycle`, `choose`, `hints`, `money_out`, `account_key`, `scan`, `org`, `tag`.
- `call` `scored-parse` (the made cases): `{"detect": score, "parse": answer or refusal}`. A detect that gives `None`
  is written `0.0`, as `importers.scores` counts it.
- `answer`: the canonical text below. `parse` is its value with `took`, `told`, `passed_over`, `unsure`, `whose` and
  `problem` (whether `importers.check` finds one); `read` is `{"found", "waves", "out"}`; a PNG is shown with its
  pixels unpacked and ECG samples unpacked, as zlib's builds differ. One past 1 MB is `{"size", "sha256"}`.

The clock stands at `now` and the zone is UTC.

## Pages of PDFs (pages.py)

```
python3 -B tools/recorder/pages.py capture --code ROOT [--packs DIR] [--tests FILE... | --features]
python3 -I -B tools/recorder/pages.py --code ROOT [--fixtures DIR] --out DIR [--packs DIR] [--fresh]
python3 -I -B tools/recorder/pages.py unpack --out DIR [--packs DIR] [--fixtures DIR]
```

`tests/fixtures/pages/` holds made-up PDFs and what 0.4.2 reads from each page, in five sets:

| Set | What it holds |
|---|---|
| `fixtures` | every PDF of `tests/fixtures/`, by its path: the lab reports, the scan, and other importers' documents |
| `tests` | each different PDF the tests of `TESTS` hand to a reader or make, whole or damaged; one past 256 KB by size and SHA-256 alone |
| `variants` | 40 variants of the Quest and Labcorp reports, made by `generate.py` with seeded rows |
| `prints` | 20 reports printed by Chromium (embedded subset fonts), seeded; dates, producer and creator written over |
| `features` | ten written by `features.py`: the text operators and fonts the layout depends on, fonts whose parts are given by reference among them; reports in a fixed-pitch grid; a cross-reference stream, object stream and predictor; LZW, ASCII85, ASCIIHex, RunLength and an incremental update; a page for each kind of picture; and each encryption with an empty user's password |

**Capture again only when a set has to change.** The server's rendered cards and summaries hold the day they were made
and `prints` are made by the machine's Chromium, so a new capture rewrites much of the packs for no change in what is
read. `--features` makes `features` alone: its two packs and the manifest are written, the rest stay byte for byte. Its
bytes are the same each time, as the streams are packed at zlib's level 0 and encryption's randomness is seeded.

**Fonts.** The PDFs of `prints` embed subsets of Liberation 1.07.4 (GPL version 2 with the font exception) and DejaVu
2.37 (the Bitstream Vera licence). Their notices and licences are in `tests/fixtures/pages/FONTS.txt`.

- `capture` needs `requirements-dev.txt`'s packages. Nothing is written, and the exit is 2, where a test fails or a
  reading runs out of time or memory or stops.
- With no word, the packs are held to their manifest and every PDF is read again and compared: `same`, or what differs.
  It needs the server's packages alone, so the workflow runs it in the image (`in_image.sh IMAGE@sha256:DIGEST OUT
  --pages`). Each PDF is read in a child forked from the check, with its own memory and time limits; `--fresh`, which
  the image run adds, starts a new Python for each. Exit 2 where this Python's pypdf isn't the version
  `requirements.txt` of `ROOT` pins.
- `unpack` writes `OUT/<id>/input.pdf`, `answer.json`, and each picture the page reader sent, named by its SHA-256.

**Packs** are as the calls' (above): `blobs` holds PDFs and pictures (`feature-blobs` those of `features`);
`manifest` is `{"whole"}` (the made sets are there), `{"set", "cases"}` and `{"case", "sha256"}`, the digest of its PDF and answer. A case is `{"case", "pdf",
"answer"}`; `pdf` is `{"blob"}`, `{"fixture"}` or `{"size", "sha256"}` (no answer). An id of `tests` ends in the first 16
digits of its PDF's digest.

**An answer** is `{"text", "reader"}`, or `{"size", "sha256"}` of one past 1 MB.

- `text`: what pypdf gives, as `{"count", "plain": [...], "layout": [...]}` with a string for each of the first 100
  pages, cut to 200,000 characters, or `null` for a page it can't read; `{"error": "encrypted" | "unreadable"}` for a
  file it doesn't open (an empty password is tried).
- `reader`: `{"plain": [...], "layout": [...]}`, the lines `ocr._PDF_READER` writes in each of its modes with the
  server's limits: `{"count"}` or `{"error"}` first, then for each page `{"page", "text"}`, `{"page", "none": why}` or
  `{"page", "image", "dpi", "size", "payload": {"blob"}}`.

## The canonical form

Every `.json` file is one value in this form, followed by one newline (`\n`).

### Layout of the text

ASCII only. Indent one space a level. Each item of a non-empty array or object is on a line of its own; `,` ends a
line with no space before the newline; `: ` (colon, one space) separates a key from its value. An empty array is `[]`
and an empty object `{}`. `{"b": [1, []], "a": {}}` is written:

```json
{
 "b": [
  1,
  []
 ],
 "a": {}
}
```

### Strings

- `"` is `\"`, `\` is `\\`; U+0008, U+000C, U+000A, U+000D, U+0009 are `\b \f \n \r \t`.
- Every other character below U+0020, and every one from U+007F up, is `\uxxxx` with **lower-case** hex:
  U+007F is `\u007f`.
- A character above U+FFFF is its UTF-16 pair: U+1F600 is `\ud83d\ude00`.
- `/` is not escaped.
- Text is never normalised: `é` composed is `\u00e9`, decomposed is `e\u0301`.
- A lone surrogate is written as its code: the three characters `a`, U+D800, `b` are `"a\ud800b"`.
- A string holding a high surrogate (U+D800 to U+DBFF) **directly followed by** a low one (U+DC00 to U+DFFF), as two
  separate code points, can't be written: it would read back as one character. It is an error, never written.

### Keys

- Order is the order the code produced. It is never sorted: `{"b":1,"a":2}` and `{"a":2,"b":1}` differ (a difference of
  its own kind, which fails, since a page or an export lists keys in that order).
- A key of the data's own that begins with `~` gets one more `~` in front: `~float` is written `"~~float"`, `~~x` is
  `"~~~x"`. A key with a single `~` in the output is therefore always one of the marks below.
- A key that isn't text is written as its text: the integer `1` as `"1"`, the float `2.5` as `"2.5"` (the float rule
  below, so `1.0` is `"1.0"`), true, false and none as `"true"`, `"false"`, `"null"`, a FHIR decimal as its text.
  Any other kind of key is an error.
- Two keys of one object written the same (the integer `1` and the text `"1"`) are an error.

### Numbers, true, false, null

- An integer is its digits, with `-` if negative: `5`, `18446744073709551617`. One of more than 4,300 digits is an error
  (Python's own limit).
- A float is what Python's `repr` gives: the shortest digits that read back as the same double (the closest of them).
  With `d` the power of ten of the first digit: if `-4 <= d < 16`, plain notation with at least one digit after the
  point (`5.0`, `0.0001`, `1000000000000000.0`); otherwise `<digit>[.<digits>]e<sign><at least two digits>`
  (`1e+16`, `1e-05`, `1.5e-07`). `-0.0` keeps its sign. `0.1+0.2` is `0.30000000000000004`.
- `5`, `5.0` and `-0.0` against `0.0` are different values and are written differently.
- true, false, null: `true`, `false`, `null`. None of them is a number.

### Marks

Values JSON can't hold, each an object of one key (laid out as any object is):

| Value | Written | Example |
|---|---|---|
| a float that is not finite | `{"~float": "nan"}`, `"inf"`, `"-inf"` | infinity is `{"~float": "inf"}` |
| a FHIR number with a fraction or exponent (`server/importers/fhir.py`'s `Decimal`) | `{"~decimal": <its text in the file>}` | `2.00` is `{"~decimal": "2.00"}` |
| a set | `{"~set": [items, sorted]}` | the set of 9 and 10 is `{"~set": [10, 9]}` |
| an importer's warning shown open (`common.Check`) | `{"~check": <text>}` | `{"~check": "Dates could be read either way"}` |
| an importer's file not read (`common.NotRead`) | `{"~notread": [text, file, why]}` | `{"~notread": ["No columns", "a.csv", true]}` |
| what raised instead of giving a value: an importer's refusal, or a layer or case that failed | `{"~refused": [the exception type's name, its words]}` | `{"~refused": ["ValueError", "No columns"]}` |
| bytes | `{"~bytes": [length, sha256 in lower-case hex]}` | `abc` is `{"~bytes": [3, "ba78…15ad"]}` |

A set's items are sorted by each item's own canonical text, as if it were written alone (no indent in front, no final
newline), compared byte by byte. So `10` comes before `9`.

A tuple is written as an array. Dates and times are the strings the code gives: the form never formats one. Any other
kind of value (a date object, a database row) is an error that names where it is, as `a.b[2]`: keys joined by `.`,
positions in brackets, `value` for the whole thing. The message never holds the value itself.

A string, integer, float, object or array is only what Python's own type is: a subclass of one (an enum, a named tuple,
a `Counter`, a string that carries more than its text) is the same error, since writing it plain would drop what it
carries. The recorder unwraps these on purpose, and no others: the FHIR `Decimal`, `Check` and `NotRead`, as in the
table (a `~refused` it makes itself, `canon.Refused(kind, words)`). A later layer that needs another adds it to `canon.py` and to this file.

Because a key is only ever text, the integer `1` and the text `"1"` as keys of two different objects read the same, as
do none and `"null"`: only two in one object are an error.

### The data folder

In every string the recorder writes, key or value, the path of the case's data folder is replaced by `<data>`:
`/tmp/rec-x1/data/files/a.pdf` is `<data>/files/a.pdf`. The recorder masks nothing else. The comparison renumbers
random values using `case.json`.

## PDFs

A PDF is recorded as what it shows, never as its bytes, which depend on zlib:

```
{"title": "…", "author": "…", "producer": "…", "language": "…",
 "pages": [{"size": [x0, y0, x1, y1], "rotate": 90, "content": ["<stream>"],
            "fonts": {"/F1": {"subtype": "/Type1", "baseFont": "/Helvetica", "encoding": "/WinAnsiEncoding"}},
            "images": {"/Im0": {"width": 6, "height": 6, "bits": 8, "colorSpace": "/DeviceRGB", "data": <bytes>}},
            "links": [{"box": [10, 20, 30.5, 40], "target": {"/A": {"/S": "/URI", "/URI": "https://example.org/a"}}}]}]}
```

Keys are in the order shown. `fonts`, `images` and `links` are always there, empty as `{}` or `[]`.

- `title`, `author`, `producer`: the information dictionary's `/Title`, `/Author` and `/Producer` (the server writes
  its own name there, and leaves it out of the emergency card on purpose); `language`: the catalogue's `/Lang`. Each key
  is there only where the file sets it (an empty text is there, as `""`).
- A text string, here and in any value below, is decoded by the first of these that applies, the byte order mark taken
  off: it starts `EF BB BF` and the rest is UTF-8; it starts `FE FF` or `FF FE`, UTF-16 in that order; its first byte
  is `00`, UTF-16BE; its second is `00`, UTF-16LE; else PDFDocEncoding. One that can't be decoded that way (a byte
  PDFDocEncoding leaves unassigned, broken UTF-16) is the bytes mark of its bytes. A string whose text begins with `/`
  or `\` gets one more `\` in front, so that it never reads as a name: the string `(/ab)` is `"\\/ab"` in the file
  (in JSON's escapes), the name `/ab` is `"/ab"`.
- A name is written with its `/`, after its `#xx` escapes are undone (`/A#20B` is `"/A B"`; a `#` not followed by two
  hex digits stays), and decoded as UTF-8, else GBK, else Latin-1.
- A number, here and below, is an integer where the file writes it without a point and a float where it has one:
  `[0, 0, 595.28, 792.0]`.
- `size`: the page's MediaBox. `rotate`: its `/Rotate` as written, `0` if none. Both, and the page's resources, are
  inherited from the page tree where the page has none.
- `content`: each stream of the page's `/Contents` in order (one stream, or each of an array; `[]` for none), with its
  filters undone, as a string with one character for each byte (byte `0xE9` is `\u00e9`, whatever the font means by it).
- `fonts`: for each font of the page's resources, in the order of that dictionary, by its resource name: `/Subtype`,
  `/BaseFont` and `/Encoding` (a name, or a dictionary kept as it is), each `null` where the font has none.
- `images`: each picture a `Do` in the content draws, by the name it is drawn with, in the order first drawn.
  `bits` is `/BitsPerComponent` and `colorSpace` is `/ColorSpace` (`null` if not set). Then, only where set:
  `imageMask`, `decode` (`/Decode`), `softMask` (`/SMask`) and `mask` (`/Mask`; a mask that is a picture is in this
  same shape, else the value as it is). `data` is last: the bytes mark of the pixels with the filters undone, or for a
  JPEG or JPEG 2000 of that file's bytes (filters packed around it are undone).
- `links`: the page's annotations of subtype `/Link`, in order: `box` is `/Rect`, `target` has `/A` and `/Dest`,
  whichever are there.
- A value taken from the file as it is (a colour space, a link's target) keeps its structure: a name is a string with
  its `/`, a string as above, a dictionary an object in its own order, a reference to a page `{"page": <number from 0>}`, any other
  reference what it refers to, and a stream its dictionary without `/Length`, `/Filter` and `/DecodeParms`, then `data`.

It is an error, so that nothing drawn is left out in silence, when a `Do` names something that isn't a picture in the
page's resources (a form, a name that isn't there), or a picture has a filter other than Flate, LZW, ASCII85,
ASCIIHex, RunLength, DCT or JPX.

Left out on purpose:

- the file's `/ID`: made at random or from the time, so no two runs agree;
- creation and modification dates: the clock's, not what was made from the files.

Also not recorded: the creator (the server writes none), XMP metadata, the fonts' own programs, widths and `/ToUnicode`
maps, a picture's `/DecodeParms` (a JPEG's colour transform among them) and `/Interpolate`, annotations other than links, inline images
apart from their place in the content, patterns and graphics states, the crop box, bookmarks and the tags of a tagged
PDF.

## Zips

```
{"entries": [["<name>", <content>, "<permissions>", "<date>"], …]}
```

`permissions` is the entry's Unix mode (the high 16 bits of its external attributes) in octal, at least four digits:
`"0600"`, `"100644"` with a file type, `"0000"` where none is set. The server writes `0600`, which keeps health records
private once unpacked. `date` is the entry's own, `"2026-11-15T12:00:02"`: local time, to the even second a zip holds;
the clock is held, so it repeats.

A PDF **can be read** when pypdf (the version `requirements.txt` pins), not in strict mode, gets through everything
above without an error. It repairs a damaged cross-reference table and the like, so a repaired file reads as its
repair. It refuses, among other things: an encrypted file that needs a password; a stream over 75,000,000 bytes, packed or unpacked (750,000,000 for ASCII85 output), or with
more than 16 filters; an array or dictionary of more than 100,000 items; a page tree more than 100 deep; and values
nested deeper than Python's recursion limit (about 1,000, which also ends a reference loop in a link's target). A zip
can be read when Python's `zipfile` opens it and reads each entry: an encrypted entry, a packing method it doesn't have
or a wrong checksum stops it. There is no limit of the form's own on a zip's size or on zips inside zips.

Entries are in the order of the zip's central directory, a name used twice appearing twice. A name is UTF-8 where the
zip flags it so, else CP437. A directory's entry ends in `/`. The zip's comment, its entries' comments and extra
fields, and how an entry is packed aren't recorded.

**A file the user gave** is compared byte for byte: its content is the bytes mark (length and SHA-256), however it is
packed and even if it is text. The caller of `zipped` names these entries (`as_given`), and a writer in another language
must use the same names:

| Zip | Entries that are the user's |
|---|---|
| Export everything | under `documents/`, `uploads/`, `journal/photos/` and `insurance/` |
| Export as FHIR | under `documents/` |
| the tax report's zip | every entry but `summary.pdf` and `payments.csv` |
| documents downloaded together | every entry |

The names are those of the zip itself, not of a zip inside it. Any other entry's content is the first of these that
applies:

1. It starts with `%PDF-`, has the bytes `/FlateDecode` somewhere in it, and can be read: `{"pdf": <as above>}`.
2. It starts with `PK\x03\x04`, can be read, and at least one of its entries isn't stored unpacked:
   `{"zip": <this same form>}`.
3. It is valid UTF-8: the string, with a BOM and `\r\n` kept as they are.
4. Otherwise: the bytes mark.

So a PDF or zip with nothing packed by zlib is compared byte for byte. A PDF the form can't cover, inside a zip, is
its bytes too.

## The importer's recording (importer.py)

```
python3 -I -B tools/recorder/importer.py --code ROOT --importer csv --out DIR [--case GLOB] [--fixtures DIR]
python3 -I -B tools/recorder/importer.py --code ROOT --importer csv --out DIR --largest
    [--memory-mb N] [--seconds N] [--answer-mb N]
```

It calls the lab spreadsheet importer itself, as what `importers.read` answers also depends on the other importers. A
case (`importer_cases/csv.py`) is one call: the files of the importer's tests, a case for each thing that decides how a
file is read (`csv/big/`: mostly empty files of millions of lines, which take seconds and
hundreds of MB each), and made-up files from one seed. `made.json` names the layers `request` and `answer`, and has `corpus`,
`{"seed", "count"}`, of the made-up files, which are made again each time and not committed. `case.json` is
`{"files", "random": []}`, and `failed` as elsewhere. `compare.py` compares two such recordings as it does any other.

The files of each case are written beside the recording, at `<DIR>.inputs/<case id>/<name>`, since a recording holds
JSON alone. A name in `files` with nothing there is a file of the upload that is missing.

`request.json` is `{"importer", "files", "call", "mapping", "header_rows", "dates", "prefer", "saved", "reported",
"edition"}`, the choices `null` where none was made:

- `call`: `detect` (the score), `reads` (a set of file names), `sniff` (what the column mapper is offered, or `null`),
  `refusal` (a sentence, or `null`), `parse` (`{"data", "warnings", "dates"?, "took",
  "problem"}`, `took` the names of the files read, sorted, and `problem` whether `importers.check` finds one in it) or `match` (`{name: saved layout's id}` for what `sniff` found, `null` where it found nothing; refused
  with the too-many-layouts sentence where `importers.read` would be).
- `mapping`, `header_rows`, `dates`, `prefer`: `parse`'s arguments. `saved`: `match`'s layouts, `[{"id", "headers",
  "columns": {index: field}}]`.
- `reported`: a list of lab names, as written in the file they came from, that a profile's remembered choices keep as
  reported (the server's `reported["csv"]`, `labmap.as_reported`); `null` for none. The call runs within
  `common.as_reported`: a name equal to one of them by `common.name_norm` (lower case, punctuation and runs of spaces as
  one space) is neither renamed by `lab-aliases.json` nor given its LOINC code.
- `edition`: `server`, or `phone`, where the column names a refusal lists are in quotes.

A call the importer refuses is `{"~refused": [the exception's type, its words]}`. Any other exception fails the case.

`--largest` records no case. For a narrow layout (date, test, value) and a wide one it looks for the most rows the
importer reads in the server's child process (`sandbox.run`, `importers.read`), by doubling and then halving, to within
one part in 200, and writes `made.json` with `largest`: the `limits`, and for each layout `rows`, `bytes`,
`answer_bytes` (the answer as the child sends it), `seconds`, `refused_rows` (the fewest seen refused) and `stopped_by`
(`memory`, `time`, `answer`, `file`, `check`, or `crash`: the child raised an error it still raises with four times the
memory; one it doesn't, as a library short of memory raises, is `memory`). The three options put smaller limits in place
of the server's. `made.json` is written after each layout. Exit 1: a layout had no file that was read, or a `crash`.

In a published image: `bash tools/recorder/in_image.sh IMAGE@sha256:DIGEST OUT --importer csv [--largest]`.
`.github/workflows/recorder.yml` records it twice in the 0.4.2 image and once from a checkout of `v0.4.2`, compares
them. `.github/workflows/recorder-largest.yml` runs `--largest` in the image, by hand or when `importer.py`, `in_image.sh` or the workflow itself changes.

