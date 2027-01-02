# What 0.4.2 answers, recorded

The reference the Rust server is held to: what the published image of 0.4.2 makes of made-up files. **Everything here
is made up.** The files and records come from `tests/fixtures`, the demo's generator and the recorder's own cases. The
keys, tokens and passwords are the recorder's: fixed, or drawn from a seeded generator, and public. Never use one.

## The image

    ghcr.io/sanguity/sanguity@sha256:8a9fe1b2a85d155a87827b2afdda2cbe8c14f0f0ae008f0225bb39eaa742bf06

Each `made.json` names the server's files in that image as
`sha256:5d01dfcc101c5b5d0023f7b69061b2891494e25ee49c65cdbf85498ae7d97475` (tools/recorder/README.md says how the
digest is made), with the versions of Python, SQLite, Unicode and pypdf.

## What is here

Each folder is one recording, in the layout `tools/recorder/README.md` states: `made.json`, then
`<case>/case.json` and one file for each layer.

| Folder | Holds | Written by |
|---|---|---|
| `server/` | every case of `record.py`, every layer | `record.py` |
| `phone/` | the phone app's requests and answers | `phone.py` |
| `importer-csv/` | the lab spreadsheet importer, call by call | `importer.py --importer csv` |
| `acts/<area>/` | what each action writes: requests, their answers, the rows and files each changes | `acts.py --area <area>` |
| `http/` | whole HTTP requests and answers (`scenes/`) and each route's body (`shapes.tsv`) | `over_http.py`, `shapes.py` |

They were made by `.github/workflows/recorder.yml` (run 52969219026, on commit ea6fa35a8), which recorded each
twice in the image and once from a checkout of `v0.4.2`. The two from the image had no difference. Between the image
and the checkout there were none but the two excused ones: the last digits of growth percentiles
(`--excuse-growth`; the C libraries differ) and the `label` of `GET /api/me` in the phone app's answers
(`--excuse-label`; where the code runs from).

`acts/` was recorded from a checkout of `v0.4.2` with the pinned packages, whose files give the same digest as the
image's. The workflow records it in the image too, and compares.

`http/` was recorded with the pinned packages from the files of `v0.4.2` as the image holds them (no pages, no
`CHANGELOG.md`, no `.git`), whose digest is the image's. The workflow records it in the image too, and compares.

## Comparing

    bash tools/recorder/in_image.sh IMAGE@sha256:DIGEST OUT                  # or --phone, or --importer csv
    python3 -I -B tools/recorder/compare.py tests/fixtures/recorded/server OUT

`compare.py A B` says where two recordings differ: exit 0 the same, 1 different, 2 they can't be compared. The
workflow records the image on each change to the recorder, the fixtures or the server, and compares it with these.

When the reference moves, its fix, its new recordings and the Rust port go in together, with what `compare.py`
printed. Copy a new recording over the old folder whole (`made.json` and every case), never file by file.

## Left out, and how each is made again

- **The lab spreadsheet cases' uploads** (`OUT.inputs` of `importer.py`, some over 50 MB). Each case in
  `tools/recorder/importer_cases/csv.py` says how its files are written, and `request.json` names them;
  `importer.materialise(case.files, folder, "tests/fixtures", module.Fixture)` writes them, as running `importer.py`
  does.
- **The start-up cases' folders** (`OUT.inputs` of `record.py`, one `tar.gz` each). `record.py --case 'startup/*'`
  makes them again from the old installs in `tests/fixtures/old-installs/` and the case's own steps.
  `startup.json` keeps each folder's digest (`before.input.sha256`), so a remade one is checked by comparing.
- **A layer over 1 MB** (the ten years of records, the demo's FHIR bundle and others) is written as a count and a
  SHA-256 for each section. `record.py --whole` writes it in full.
- **The made-up data folders** for the Rust store are in `crates/store/tests/data/recorded/`.
- **The key functions** (`keys.py`) aren't recorded here.
