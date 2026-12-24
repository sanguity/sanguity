# CasaOS / ZimaOS app

[`Sanguity/docker-compose.yml`](Sanguity/docker-compose.yml) is an app for the
[CasaOS AppStore](https://github.com/IceWhaleTech/CasaOS-AppStore) (also ZimaOS's), in its v2 format: a normal
compose file with one top-level `x-casaos` block. (#1757) Each service also has its own, describing its variables,
ports and folders: the AppStore's docs call these legacy, but most of its apps carry them and its v1 zip shows them.
The words, links and pictures in them come from [`deploy/store.yaml`](../store.yaml) (see
[`deploy/README.md`](../README.md)). It runs the four services of [`compose.release.yaml`](../../compose.release.yaml)
on the published image. CasaOS fills in `$AppID`, `$PUID`, `$PGID` and `$TZ`; `x-casaos.main` is `web`, opened at
port 8730.

| Folder on the device | Mounted at |
|---|---|
| `/DATA/AppData/sanguity/data` | `/data` |
| `/DATA/AppData/sanguity/key` | `/run/secrets/sanguity` (the encryption key, apart from the data; read-only except for setup) |
| `/DATA/AppData/sanguity/backups` | `/backups` (where Sanguity writes its backups, on the schedule set under **Settings → Install → Backups**; copy them off the device too) |
| `/DATA/AppData/sanguity/watch` | `/watch` (read-only in the app, for its summaries and backups, except `keys/`) |
| `/DATA/AppData/sanguity/records` | `/srv/records`, read-only |
| `/DATA/AppData/sanguity/config` | `/config`, read-only (`sources.json`, `settings.json`, `corrections.json`) |

The setup code is in the logs of `sanguity-app`, and in `/DATA/AppData/sanguity/data/setup-code.txt`.

For commands and restoring a backup, see the README's
[Running a command on each kind of install](../../README.md#running-a-command-on-each-kind-of-install) and
[Backup and restore](../../README.md#backup-and-restore).

## Before the AppStore: install it as a custom app

In CasaOS, App Store → Custom Install → Import, paste `docker-compose.yml`, and install. CasaOS fills in the
variables as it would for a store app.

**Updating it:** the file names one version (`image: ghcr.io/sanguity/sanguity:X.Y.Z`), so **Check then update** only fetches
that one again. Back up, then in the app's settings change the image's tag to the new version on each of the four
services (setup, app, web and receiver), and save.

Built-in HTTPS (Settings → Install → General → Host, a certificate and key in the data folder) is the app's own port
8443, and the sharing port (Settings → Install → General → Sharing port, #1339) is 8444 (default host port 8732).
Neither is published by default: uncomment the app's `ports:` lines in `docker-compose.yml` (or add the port in
CasaOS's settings for the app) once it's set. A URL base needs nothing here: the web container reads it
from the data folder and serves under it.

## Submitting it to the AppStore

1. Tag a release first (the image must exist), and make the GHCR package public (see [`../README.md`](../README.md)).
   Set the image tags and `x-casaos.version` to the release.
2. Fork [IceWhaleTech/CasaOS-AppStore](https://github.com/IceWhaleTech/CasaOS-AppStore) and copy `casaos/Sanguity/`
   from the release's `store-files-X.Y.Z.tar.gz` (see [`../README.md`](../README.md)) to `Apps/Sanguity/`: the
   compose file with the icon, thumbnail and screenshots beside it, as the other apps have them, already linked at
   `cdn.jsdelivr.net/gh/IceWhaleTech/CasaOS-AppStore@main/Apps/Sanguity/`. Their docs
   (`docs/specs/compose-and-x-casaos.md`, `docs/specs/assets-and-i18n.md`) give the sizes.
3. The release's deploy test ran their `scripts/build_dist.sh` and `validate-compose` on this folder, then installed
   what they built: link that run in the pull request.
4. Open a pull request there, as their `CONTRIBUTING.md` describes. Say it's a new app, what it does, and how you
   checked it.
5. For each later release, open a pull request replacing `Apps/Sanguity/` with the new release's folder.
