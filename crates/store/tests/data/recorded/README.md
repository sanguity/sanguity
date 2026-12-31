# What 0.4.2 makes of a data folder

Recorded by `tools/recorder/layers/folder.py` from the server's own code, for the store crate to be held to.
**Everything here is made up**, and **every key and secret here is a throwaway made for tests**, those inside the
archives included (the data keys, setup codes, sign-in secrets and tokens), public from the day it was committed. Never
seal anything real with one.

| Folder or backup | The key that opens it |
|---|---|
| `full`, `restores` | `key` beside this file: the bytes 0 to 31, which other tests of the repository use too |
| `new`, `stops` | each its own, generated at the folder's first start: the `key` member of its own folder archives (`new/folder.tar.gz`, `stops/<n>.tar.gz`); it opens `new`'s backup too |
| `old-<version>` | the old install's own: the `key` member of `old-<version>/folder.tar.gz`, as in `tests/fixtures/old-installs/` |

| File | What it holds |
|---|---|
| `key` | the key of `full` and `restores` |
| `new.json`, `new/folder.tar.gz` | a new install after its first start: `sqlite_master`, every `meta` row, files with their modes, the folder |
| `old-<version>.json`, `old-<version>/folder.tar.gz` | each old install (`tests/fixtures/old-installs/`), settled by one start |
| `full.json`, `full/folder.tar.gz` | a folder with a row in every table: each table's rows, sealed values opened, and in `texts` each sealed column's stored text, that opened, and its styles; `filler` names the tables whose rows the recorder made up itself for want of a writer: none now |
| `<case>/backup/` | a backup of `new`, of each settled old install and of `full`; what it holds is under `backup` in the case's JSON: the members in order with their modes, the manifest with what is sealed in it opened |
| `restores.json` | `full`'s backup restored over today's folder of this install changed since (`kept`), none, one that can't be read, another install's, going back from an update, with a profile deleted since (`deleted`), and with a known browser forgotten and a calendar feed revoked since (`revoked`): today's rows and the result's, each as what differs from the backup's, what the restore reported, and `restore-under-way.json` after each step |
| `restores/` | the folder and the backup the restores start from |
| `stops.json`, `stops/<n>.tar.gz`, `stops/phone.tar.gz` | a restore stopped after each step it notes and each move it makes: the folder left, and what putting it back makes of it; `phone` is one more, of a folder whose backup holds phone data, which the restore is handing over |
| `activity.json` | lines of the activity log with items, sessions and private items, which `full` has none of, written by the server's own functions, and what each reader is given (`tools/recorder/activity_lines.py`) |
| `commits.tsv` | every place the server opens a transaction: the tables written, the files touched, what runs after |

A folder's archive holds `data/`, the data folder without its temporary files, backups or key, and `key`. The paths its
rows keep are under `/data`; a backup's database, a stopped restore's folder and `full.json`'s `texts` keep the paths
they were made at, under `/tmp/sanguity-recorder-folder/<case>/data`. Styles: `c` compact JSON, `d` the default separators, `+` letters outside ASCII kept, `?`
where an ASCII text doesn't say which, `t` plain text.

Some tables' rows come from the server's own writers with what they ask of the network, the updater or a browser stood
in: the update and the off-site copy go nowhere, the backup run's archive is a few fixed bytes (its `size`, and the
copy's `size` and `sha256`, are of those), and the passkey's public key is a fixed test key in the form a browser gives (COSE, ES256), public like the rest: its
private half is the bytes 1 to 32.

`news_seen.at` in `old-0.2.0`, `old-0.2.1`, `old-0.3.0` and `old-0.3.7` is set by the recorder, to the cases' instant:
the schema step that makes the table stamps it by SQLite's own clock.

Made again, and replaced, by:

    python3 -I -B tools/recorder/record.py --code ROOT --fixtures tests/fixtures --out OUT --case 'folder/*' --layer folder
    python3 -I -B tools/recorder/layers/folder.py --collect OUT crates/store/tests/data/recorded ROOT

(inside the image: `bash tools/recorder/in_image.sh IMAGE@sha256:DIGEST OUT --case 'folder/*' --layer folder`, then the
second line). The recorder's workflow does this from the image, keeps the result in the run's `recordings` artifact and
fails where it differs from these (`folder.py --compare`: an archive by its members, their bytes, and each database's rows).
