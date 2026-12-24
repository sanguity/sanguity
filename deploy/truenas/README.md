# TrueNAS app

[`sanguity/`](sanguity/) is a TrueNAS app in the layout of the [TrueNAS apps catalog](https://github.com/truenas/apps)
(`ix-dev/community/<app>/`), for TrueNAS 24.10 and later:

| File | What it is |
|---|---|
| `app.yaml` | The catalog entry: name, version, the image's `app_version`, the app library version, run-as user, and what TrueNAS's metadata script fills in (`lib_version_hash`, `run_as_context`, `risks`), committed as it writes them |
| `item.yaml` | Categories, icon and screenshots for the catalog page |
| `ix_values.yaml` | The image (`ghcr.io/sanguity/sanguity:<version>`) and the container names |
| `questions.yaml` | The install form: time zone, user and group, the four ports (web 38730, phone uploads 38731, built-in HTTPS 38443 and sharing port 38732, both off until published), the six storage locations, labels, resources |
| `templates/docker-compose.yaml` | Renders the four services with TrueNAS's app library, plus its `permissions` container |
| `templates/test_values/basic-values.yaml` | Values TrueNAS's CI renders and starts the app with |

It runs `setup`, `app`, `web` and `receiver` like [`compose.release.yaml`](../../compose.release.yaml). All four run
as the chosen user (568, `apps`, by default). TrueNAS's `permissions` container hands each storage location to
that user before setup starts, so setup doesn't need root as it does in compose. Setup is the library's one-time
helper, on no network; the app, web and receiver share an internal network of the app's (web passes `/api/` to the app
over it). Storage defaults to ixVolumes (datasets TrueNAS creates); each one can be a host path instead:

| Storage | Mounted at | Note |
|---|---|---|
| Data | `/data` | the database and each profile's files |
| Encryption Key | `/run/secrets/sanguity` | apart from the data; read-only except for setup. Keep a copy elsewhere |
| Backups | `/backups` | where Sanguity writes its backups, on the schedule set under **Settings → Install → Backups** or with `python -m server.manage backup`. Copy them off this machine too |
| Watch Data | `/watch` | the receiver's data; the app reads its summary and, for backups, its data, and writes the receiver's per-profile secrets (`keys/`) |
| Record Exports | `/srv/records` | read-only; for `sources.json`; can stay empty |
| Config | `/config` | read-only; `sources.json`, `settings.json`, `corrections.json`; can stay empty |

Each container's `/tmp` is a tmpfs, in memory: 64 MiB, but the app's and setup's are half the memory limit (1 GiB of the 2 GiB
default), as an import reads its upload decrypted there and nowhere on a disk. To import an upload larger than that
(an Apple Health export unpacks to several times its zip), raise **Memory** under Resources; one that won't fit is
refused, saying how much it needs. nginx passes large answers (Export everything) on without its temporary files.

After installing, the app's notes (on its page under Apps) say where the setup code is: the logs of the app container
(Apps → Sanguity → Workloads → app → logs), and `setup-code.txt` in the Data storage.

For commands and restoring a backup, see the README's
[Running a command on each kind of install](../../README.md#running-a-command-on-each-kind-of-install) and
[Backup and restore](../../README.md#backup-and-restore).

## Before the catalog: install it as a custom app

Until it's in the catalog, `compose.release.yaml` installs as a custom app: Apps → Discover → ⋮ → Install via YAML.
Replace each `${...}` with its value, or with the default after `:-`, and use absolute host paths. That's what
`docker/dev-stack.sh --truenas-app` does for a checkout. Set the app's `SANGUITY_DEPLOYMENT` to `truenas` instead of
`release`, so Sanguity says how to update it here and not with Docker Compose's commands.

**Updating it:** the YAML names one version, so TrueNAS never finds a newer one by itself. Back up, then press Edit in
the app's Application Info, put the new version in place of the old in every image line, and save.

## Submitting it to the catalog

The owner does this, in their own words: nothing in this repository posts to truenas/apps.

1. Tag a release first (the image must exist), and make the GHCR package public (see [`../README.md`](../README.md)).
2. Open an issue on [truenas/apps](https://github.com/truenas/apps) first, as their `CONTRIBUTIONS.md` asks; then
   fork it and copy `truenas/sanguity/` from the release's `store-files-X.Y.Z.tar.gz` (see
   [`../README.md`](../README.md)) to `ix-dev/community/sanguity/`. Its image is already pinned by digest, the way the
   other apps' are (`"1.2.0@sha256:..."`), and `app_version` is the release.
3. Keep `version` at `1.0.0`. The catalog moves daily, so on the day, before copying: if their `library/hashes.yaml`
   has a newer library than `app.yaml`'s `lib_version`, or `python3 .github/scripts/port_validation.py` finds one of
   our default ports taken, change it here first (`lib_version` and `lib_version_hash`, or the port in
   `questions.yaml`; and in [`../catalogs.env`](../catalogs.env) `TRUENAS_APPS` to their newest commit, with
   `TRUENAS_VALIDATION`'s digest), then build the files again as in step 5.
4. The release's deploy test ran their `ci.py` on this folder with each test values file, and the `templates` job their
   `check_metadata.py` and `port_validation.py`: link that run in the pull request.
5. Open a draft pull request linking the issue, and attach `docs/stores/icon-1024.png` and the five
   `docs/stores/gallery-N-2160x1350.png`, in order. Their reviewer uploads them to `media.sys.truenas.net`, where
   `app.yaml` already links them (`icons/icon.png`, `screenshots/screenshot1.png` to `screenshot5.png`, in that
   order). If the reviewer gives other addresses, change `stores.truenas.media` (or the names in `stores.py`'s
   `truenas_pictures`), run `python3 deploy/stores.py`, then `python3 deploy/stores.py bundle --version X.Y.Z
   --digest <the digest in the release's image-digest.txt> --out /tmp/store-files` and copy `truenas/sanguity/` from
   there again.

Their Renovate bot then proposes new image tags as releases are published.
